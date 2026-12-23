from parser.maps import get_section_type


class ItemCardParser:
    def __init__(self, parsed_items, abilities):
        self.parsed_items = parsed_items
        self.abilities = abilities
        self.used_attributes = []

    def run(self):
        """Parse all items in parsed_items."""
        output = {}
        for key, item in self.parsed_items.items():
            try:
                parsed = self._parse_item_card(key, item)
                if parsed:
                    output[key] = parsed
            except Exception as e:
                raise Exception(f'Failed to parse item card for {key}: {e}')
        return output

    def _parse_item_card(self, key, item):
        """Parse a single item card."""
        self.item_key = key
        self.item = item
        self.used_attributes = [
            'Name',
            'Description',
            'Cost',
            'Tier',
            'ChristmasBrokerTier',
            'Slot',
            'Activation',
            'Components',
            'TargetTypes',
            'ShopFilters',
            'Id',
            'IsDisabled',
            'StreetBrawl',
            'PropertyUpgrades',
            'CorruptedUpgrades',
            'IsImbue',
        ]

        card = {
            'Key': key,
            'Name': item.get('Name', key),
            'Description': item.get('Description', ''),
            'Cost': item.get('Cost'),
            'Tier': item.get('Tier'),
            'Slot': item.get('Slot'),
            'Activation': item.get('Activation'),
            'Components': item.get('Components'),
            'TargetTypes': item.get('TargetTypes'),
            'ShopFilters': item.get('ShopFilters'),
            'IsDisabled': item.get('IsDisabled'),
            'StreetBrawl': item.get('StreetBrawl'),
            'IsImbue': item.get('IsImbue'),
        }

        if item.get('ChristmasBrokerTier') is not None:
            card['ChristmasBrokerTier'] = item['ChristmasBrokerTier']

        # Parse tooltip sections if available
        raw_ability = self.abilities.get(key)
        tooltip_sections = raw_ability.get('m_vecTooltipSectionInfo') if raw_ability else None
        if tooltip_sections:
            card.update(self._parse_tooltip_sections(tooltip_sections))

        # Include property upgrades
        if 'PropertyUpgrades' in item:
            card['Upgrades'] = item['PropertyUpgrades']

        if 'CorruptedUpgrades' in item:
            card['CorruptedUpgrades'] = item['CorruptedUpgrades']

        # Parse remaining attributes inline
        card.update(self._parse_remaining_attributes())

        # Check if this item has an active ability (non-passive, non-innate section)
        has_active_ability = False
        if tooltip_sections:
            for section in tooltip_sections:
                raw_type = section.get('Type') or section.get('m_eAbilitySectionType')
                human_type = get_section_type(raw_type)
                if human_type and human_type not in ['Passive', 'Innate']:
                    has_active_ability = True
                    break

        # Promote AbilityCooldown if item has active ability OR cooldown != 1
        should_promote_cooldown = False
        if 'Other' in card and 'AbilityCooldown' in card['Other']:
            ability_cd_value = card['Other']['AbilityCooldown'].get('Value')
            if has_active_ability or (ability_cd_value is not None and ability_cd_value != 1):
                should_promote_cooldown = True

        if should_promote_cooldown:
            ability_cd = card['Other']['AbilityCooldown']
            info_keys = [k for k in card if k.startswith('Info')]

            # Filter Info entries: Type exists, not 'Innate'
            valid_infos = [card[k] for k in info_keys if card[k].get('Type') is not None and card[k].get('Type') != 'Innate']

            if valid_infos:
                first_info = valid_infos[0]
                # Only set if Cooldown or ChargeUp is missing
                if first_info.get('Cooldown') is None and first_info.get('ChargeUp') is None:
                    first_info['Cooldown'] = ability_cd.get('Value')

                    # Remove from Other
                    del card['Other']['AbilityCooldown']
                    if not card['Other']:
                        del card['Other']

        return card

    def _parse_tooltip_sections(self, sections):
        """Parse Info sections into Main/Alt blocks.
        Each entry in m_vecSectionAttributes becomes its own Info section."""
        ui_sections = {}
        index = 1

        for section in sections:
            raw_type = section.get('Type') or section.get('m_eAbilitySectionType')
            human_type = get_section_type(raw_type)

            entries = section.get('Entries') or section.get('m_vecSectionAttributes') or []

            for entry in entries:
                parsed = {
                    'Type': human_type,
                    'DescKey': None,
                    'Cooldown': None,
                    'ChargeUp': None,
                    'Main': [],
                    'Alt': [],
                }

                # Description key
                parsed['DescKey'] = entry.get('m_strLocString') or entry.get('LocString') or entry.get('m_strLocStringOverride')

                # Elevated properties (always Main)
                elevated_props = entry.get('m_vecElevatedAbilityProperties') or []
                for key in elevated_props:
                    prop_obj = self._build_prop_object(key)
                    if prop_obj:
                        parsed['Main'].append(prop_obj)
                        self.used_attributes.append(key)

                # Important properties (Main, or Cooldown/ChargeUp)
                important_props = entry.get('ImportantProperties') or entry.get('m_vecImportantAbilityProperties') or []
                for prop in important_props:
                    if isinstance(prop, dict):
                        key = prop.get('Key') or prop.get('m_strImportantProperty')
                        value_key = prop.get('m_strStatusEffectValue') or prop.get('StatusEffectValue')
                    else:
                        key = prop
                        value_key = None

                    status_effect = None
                    if key and key.startswith('StatusEffect'):
                        status_effect = key[len('StatusEffect') :]

                    self._assign_prop(
                        parsed,
                        key,
                        target='Main',
                        value_key=value_key,
                        status_effect=status_effect,
                    )

                # Normal properties (Alt, or Cooldown/ChargeUp)
                normal_props = entry.get('Properties') or entry.get('m_vecAbilityProperties') or []
                for key in normal_props:
                    self._assign_prop(parsed, key, target='Alt')

                ui_sections[f'Info{index}'] = parsed
                index += 1

        return ui_sections

    def _assign_prop(self, parsed, key, target, value_key=None, status_effect=None):
        """Assign a property to Main/Alt, or extract Cooldown/ChargeUp."""
        if not key:
            return

        if key in ['AbilityCooldown', 'AbilityChargeUpTime', 'ProcCooldown']:
            if key == 'AbilityCooldown':
                parsed['Cooldown'] = self.item.get(key)
                self.used_attributes.append(key)
            elif key == 'ProcCooldown':
                prop_obj = self._build_prop_object(key)
                if prop_obj:
                    parsed['Cooldown'] = prop_obj.get('Value')
                    self.used_attributes.append(key)
            else:
                parsed['ChargeUp'] = self.item.get(key)
                self.used_attributes.append(key)
        else:
            if value_key:
                linked = self._build_linked_prop(value_key, status_effect)
                if linked:
                    parsed[target].append(linked)
                    self.used_attributes.append(value_key)
                    return

            prop_obj = self._build_prop_object(key)
            if prop_obj:
                parsed[target].append(prop_obj)
                self.used_attributes.append(key)

    def _build_linked_prop(self, value_key, status_effect=None):
        """Emit a status effect's linked value using the ability-card layout.

        Item abilities can declare:

            {"m_strImportantProperty": "StatusEffectStun",
             "m_strStatusEffectValue": "StunDuration"}

        The linked property becomes the key, with StatusEffect metadata, e.g.
        Key=StunDuration, StatusEffect=Stun, Value=0.75.
        """
        prop_obj = self._build_prop_object(value_key)
        if not prop_obj or prop_obj.get('Value') is None:
            return None

        if status_effect:
            prop_obj['StatusEffect'] = status_effect
            prop_obj.setdefault('Type', 'duration')

        return prop_obj

    def _build_prop_object(self, prop_key):
        """Build a property object for an item attribute, including scale if available."""
        if prop_key not in self.item:
            if prop_key.startswith('StatusEffect'):
                return {'Key': prop_key, 'Value': None}
            return None  # safely skip missing attributes

        value = self.item[prop_key]
        raw_attr = self._get_raw_item_attr(prop_key)

        # start with Key at the top
        obj = {'Key': prop_key}

        # Base value
        if isinstance(value, dict):
            obj.update(value)
        else:
            obj['Value'] = value

        # Safe scaling handling
        if raw_attr:
            scale_func = raw_attr.get('m_subclassScaleFunction')
            if isinstance(scale_func, dict):
                raw_scale_value = scale_func.get('m_flStatScale')
                base_value_str = raw_attr.get('m_strValue') or value
                scale_type = scale_func.get('m_eSpecificStatScaleType')
                if raw_scale_value is not None and scale_type:
                    try:
                        from parser.maps import get_scale_type

                        try:
                            human_type = get_scale_type(scale_type)
                        except (KeyError, ValueError, TypeError):
                            human_type = None  # unknown scale type is safely ignored

                        if human_type:
                            scale_value = float(raw_scale_value)
                            base_value = float(base_value_str)
                            obj['Value'] = base_value
                            obj['Scale'] = {'Value': scale_value, 'Type': human_type}
                    except (ValueError, TypeError):
                        pass

            # CSS class and other attributes
            type = raw_attr.get('m_strCSSClass') or raw_attr.get('CSSClass')
            if type:
                obj['Type'] = type

            usage = raw_attr.get('m_eStatsUsageFlags')
            if usage:
                obj['UsageFlags'] = usage

            override = raw_attr.get('m_strLocTokenOverride')
            if override:
                obj['LocTokenOverride'] = override

        self.used_attributes.append(prop_key)
        return obj

    def _parse_remaining_attributes(self):
        """Process leftover item attributes into a single 'Other' category."""
        other = {}

        for prop in self.item:
            if prop in self.used_attributes:
                continue

            entry = self._build_prop_object(prop)
            if entry is None:
                continue

            other[prop] = entry

        return {'Other': other} if other else {}

    def _get_raw_item_attr(self, attr_key):
        """Return the raw ability attribute data for a given item key."""
        raw = self.abilities.get(self.item_key)
        if not raw:
            return None

        merged = {}
        props = raw.get('m_mapAbilityProperties', {})
        if isinstance(props, dict):
            merged.update(props)

        elevated = raw.get('m_vecElevatedAbilityProperties', {})
        if isinstance(elevated, dict):
            merged.update(elevated)
        elif isinstance(elevated, list):
            for entry in elevated:
                if isinstance(entry, dict) and 'm_strPropertyName' in entry:
                    merged[entry['m_strPropertyName']] = entry
                elif isinstance(entry, str):
                    merged[entry] = entry

        return merged.get(attr_key)
