from collections import defaultdict
from typing import TypedDict

from loguru import logger

from utils import num_utils, string_utils

SUPPORTED_LANGS = ['english']

BASE_HEADER_PROPS = (
    'AbilityCharges',
    'AbilityChannelTime',
    'AbilityCooldownBetweenCharge',
    'AbilityCooldown',
    'AbilityCastDelay',
    'AbilityCastRange',
    'AbilityDuration',
    'Radius',
)


class ParsedProp(TypedDict):
    key: str | None
    requires_upgrade: bool
    status_effect_key: str | None
    status_effect: str | None
    show_prop: bool


class AbilityCardsParser:
    """
    Takes in parsed hero data (hero-data.json) and for each hero, format their abilities for
    display in the Wiki Ability Cards
    This is with the aim of matching the in-game layout

    Components of the ability card UI:

    *Info[x]* - Info section that contains a number of main attributes, sometimes with a description.
    Although rare, some abilities have multiple info sections.
    Info section contains:
    - *Main* - Main attributes of the ability
    - *Alt* - Other attributes that are displayed below the main ones
    - *Description* - Description of the info section

    *Upgrades* - The three upgrades that modify the ability

    Remaining data categories contain those that do not appear in Info[x].
    Important ones include *Cooldown* and *Charges*, as those are specifically shown in the
    top corners of the ability card
    """

    def __init__(self, abilities, parsed_heroes, language, localizations):
        self.abilities = abilities
        self.parsed_heroes = parsed_heroes
        self.language = language
        self.localizations = localizations
        self.localization_updates = {}

        self.DESC_KEY_IGNORE_LIST = [
            'citadel_ability_chrono_kinetic_carbine_t1_desc',
            'ability_smoke_bomb_t1_desc',
        ]

        self.not_found_localization_keys = []

    def run(self):
        output = {}
        for self.hero_key, self.hero in self.parsed_heroes.items():
            hero_abilities = {'Name': self.hero['Name']}
            for self.ability_index, ability in self.hero['BoundAbilities'].items():
                try:
                    parsed_ui = self._parse_ability_card(ability)
                    if parsed_ui is not None:
                        hero_abilities[self.ability_index] = parsed_ui
                except Exception as e:
                    # only exit the parser for a supported wiki language
                    # AND hero is not unreleased
                    err_message = (
                        f'Failed to parse ui - hero: {self.hero["Name"]}, ability: '
                        f'{self.ability_index} - {ability["Key"]}, language: {self.language} - {e}'
                    )

                    if self.language in SUPPORTED_LANGS and not self.hero['InDevelopment']:
                        logger.error(err_message)
                        raise e
                    else:
                        logger.trace(err_message)

            output[self.hero_key] = hero_abilities

        return (output, self.localization_updates)

    def _update_localization(self, key: str, value: str):
        """Update localization, prioritizing released heroes over unreleased ones."""
        if not self.hero.get('InDevelopment', False) or key not in self.localization_updates:
            self.localization_updates[key] = value

    def _parse_ability_card(self, ability):
        self.ability = ability
        self.ability_key = ability['Key']

        parsed_ui = {
            'Key': self.ability_key,
            'Name': self._get_localized_string(self.ability_key, fallback=f'Unknown({self.ability_key})'),
        }

        ability_desc_key = self.ability_key + '_desc'
        # some description keys are not found as they have a specific description per info section
        if ability_desc_key in self.localizations[self.language]:
            ability_desc = self._get_localized_string(self.ability_key + '_desc')
            # required variables to insert into the description
            format_vars = (
                self.ability,
                {'ability_key': self.ability_index},
                {'hero_name': self.hero['Name']},
                self.localizations[self.language],
            )
            ability_desc = string_utils.format_description(ability_desc, *format_vars)
            parsed_ui['DescKey'] = ability_desc_key

            # Prioritize released heroes to prevent WIP hero names from overwriting live ones
            self._update_localization(ability_desc_key, ability_desc)

        raw_ability = self._get_raw_ability()

        # Some heroes do not have ui information, so are likely unplayable or in development
        # TODO - a check for if hero is in development to make sure
        if 'm_AbilityTooltipDetails' not in raw_ability:
            return None

        info_sections = raw_ability['m_AbilityTooltipDetails']['m_vecAbilityInfoSections']

        handled_keys = [
            'm_strAbilityPropertyUpgradeRequired',
            'm_vecAbilityPropertiesBlock',
            'm_strLocString',
            'm_strTechPowerFromWeaponDamageLocString',
            'm_vecBasicProperties',
        ]

        # track used attributes to avoid duplicate values in other categories
        self.used_attributes = ['Key', 'Name', 'Upgrades']
        for index, info_section in enumerate(info_sections):
            for key in info_section:
                if key not in handled_keys:
                    raise Exception(f'Unhandled key in info section {key}')

            # Each info section consists of some combination of
            # title, description, main properties, and alternate properties
            parsed_info_section = {
                'Main': {},
                'Alt': [],
            }

            # Some info boxes should only display when a certain attribute has been upgraded
            # For simplicity, this is stored as the upgrade index
            required_prop = info_section.get('m_strAbilityPropertyUpgradeRequired')
            if required_prop not in ['', None]:
                for upgr_index, upgrade in enumerate(self.ability['Upgrades']):
                    if upgrade.get(required_prop) is not None:
                        parsed_info_section['RequiresUpgradeIndex'] = upgr_index
                        break
                if parsed_info_section.get('RequiresUpgradeIndex') is None:
                    logger.warning(f'No upgrade found for required property {required_prop}')

            desc_key = info_section.get('m_strLocString')
            if desc_key is not None and desc_key != '':
                # localization keys are prefixed with a "#", remove it
                if desc_key.startswith('#'):
                    desc_key = desc_key[len('#') :]
                else:
                    raise Exception(f'Invalid description key {desc_key}, expecting the # prefix')
                if desc_key in self.localizations[self.language]:
                    # raise Exception(f'Missing description for key {desc_key}')

                    description = self._get_localized_string(desc_key)
                    # required variables to insert into the description
                    format_vars = (
                        self.ability,
                        {'ability_key': self.ability_index},
                        {'hero_name': self.hero['Name']},
                        self.localizations[self.language],
                    )
                    parsed_info_section['DescKey'] = desc_key

                    description = string_utils.format_description(description, *format_vars)

                    # update localization file with formatted description
                    self._update_localization(desc_key, description)

            # some blocks might just be a description
            if 'm_vecAbilityPropertiesBlock' in info_section:
                parsed_info_section['Main'] = self._parse_main_block(info_section)

            if 'm_vecBasicProperties' in info_section:
                parsed_info_section['Alt'] = self._parse_alt_block(info_section)

            parsed_ui[f'Info{index + 1}'] = parsed_info_section

        parsed_ui['Upgrades'] = self._parse_upgrades()

        parsed_ui.update(self._parse_rest_of_data())

        return parsed_ui

    def _parse_main_block(self, info_section):
        main_block = {'Props': []}

        props_block = info_section['m_vecAbilityPropertiesBlock']
        for props in props_block:
            title = None
            title_key = props.get('m_strPropertiesTitleLocString')
            if title_key is not None:
                title_key = title_key.replace('#', '')
                if title_key != '':
                    title = self._get_localized_string(title_key)

            ability_props = props.get('m_vecAbilityProperties')
            if not ability_props:
                continue

            for ability_prop in ability_props:
                if title is None:
                    prop_object = {}
                else:
                    prop_object = {'Title': title}

                parsed_prop = self._parse_ability_prop(ability_prop)

                attr_key = parsed_prop['key']
                if attr_key is None:
                    raise Exception(f'Missing value for ability {self.ability["Name"]}')

                # This is probably an upgrade attr that is not tagged as such, so it will
                # not be shown in the main block
                if attr_key not in self.ability:
                    continue

                raw_attr = self._get_raw_ability_attr(attr_key)
                if self._is_hidden_prop(raw_attr):
                    prop_object['Hidden'] = True

                name_key = raw_attr.get('m_strLocTokenOverride')
                if name_key:
                    prop_object.update(
                        {
                            'Key': attr_key,
                            'NameKey': name_key,
                            'Name': self._get_localized_string(name_key + '_label', fallback=f'Unknown({name_key})'),
                        },
                    )
                else:
                    prop_object.update(
                        {
                            'Key': attr_key,
                            'Name': self._get_localized_string(attr_key + '_label', fallback=f'Unknown({attr_key})'),
                        },
                    )

                if parsed_prop['status_effect']:
                    prop_object['StatusEffect'] = parsed_prop['status_effect']

                attr_value = self.ability[attr_key]
                if isinstance(attr_value, dict):
                    prop_object.update(attr_value)
                else:
                    prop_object['Value'] = attr_value

                attr_type = raw_attr.get('m_strCSSClass')
                if attr_type is not None:
                    prop_object['Type'] = attr_type

                self.used_attributes.append(attr_key)

                main_block['Props'].append(prop_object)

        return main_block

    def _parse_ability_prop(self, ability_prop):
        attribute: ParsedProp = {'key': None, 'requires_upgrade': False, 'status_effect_key': None, 'status_effect': None, 'show_prop': False}

        for attr, value in ability_prop.items():
            match attr:
                case 'm_strStatusEffectValue':
                    attribute['status_effect_key'] = value

                case 'm_strImportantProperty':
                    attribute['key'] = value
                    if value.startswith('StatusEffect'):
                        attribute['status_effect'] = value.replace('StatusEffect', '')

                case 'm_bRequiresAbilityUpgrade':
                    attribute['requires_upgrade'] = value

                case 'm_bShowPropertyValue':
                    attribute['show_prop'] = value
                    continue

                case _:
                    logger.error('Unhandled property', attr)

        if attribute['status_effect_key'] and attribute['show_prop']:
            attribute['key'] = attribute['status_effect_key']

        return attribute

    def _parse_alt_block(self, info_section):
        alt_block = []
        for prop in info_section['m_vecBasicProperties']:
            prop_object = {}

            raw_attr = self._get_raw_ability_attr(prop)
            if not raw_attr:
                logger.warning(f'No raw attr found for prop {prop}')
                continue

            if self._is_hidden_prop(raw_attr):
                prop_object['Hidden'] = True

            name_key = raw_attr.get('m_strLocTokenOverride')
            if name_key:
                prop_object.update(
                    {
                        'Key': prop,
                        'NameKey': name_key,
                        'Name': self._get_localized_string(name_key + '_label', fallback=f'Unknown({name_key})'),
                    },
                )
            else:
                prop_object.update(
                    {
                        'Key': prop,
                        'Name': self._get_localized_string(prop + '_label', fallback=f'Unknown({prop})'),
                    },
                )

            prop_value = self.ability.get(prop)
            if isinstance(prop_value, dict):
                prop_object.update(prop_value)
            else:
                prop_object['Value'] = prop_value

            attr_type = raw_attr.get('m_strCSSClass')
            if attr_type is not None:
                prop_object['Type'] = attr_type

            alt_block.append(prop_object)

            self.used_attributes.append(prop)
        return alt_block

    def _parse_rest_of_data(self):
        """
        Parse any data that has not been included in the main or alt block of the info section
        """
        rest_of_data = {
            'Headers': {},
            'Cooldown': {},
            'Duration': {},
            'Range': {},
            'Cast': {},
            'Move': {},
            'Damage': {},
            'Health': {},
            'Buff': {},
            'Debuff': {},
            'Other': {},
        }

        tooltip_details = self._get_raw_ability().get('m_AbilityTooltipDetails', {}) or {}
        header_props = set(BASE_HEADER_PROPS) | set(tooltip_details.get('m_vecAdditionalHeaderProperties') or [])

        for prop in self.ability:
            data = {
                'Name': self._get_ability_display_name(prop),
            }

            raw_attr = self._get_raw_ability_attr(prop)
            if raw_attr is None:
                continue

            if self._is_hidden_prop(raw_attr):
                data['Hidden'] = True

            prop_value = self.ability.get(prop)

            # this set of data can contains a lot of zeroes, which are of no use
            if num_utils.is_zero(prop_value):
                continue

            if isinstance(prop_value, dict):
                data.update(prop_value)
            else:
                data['Value'] = prop_value

            attr_type = raw_attr.get('m_strCSSClass')
            if attr_type is not None:
                data['Type'] = attr_type

            # These props are the ability card's header attributes
            if prop in header_props:
                rest_of_data['Headers'][prop] = data
                continue

            # skip any attributes that are already placed in other categories
            if prop in self.used_attributes:
                continue

            match attr_type:
                case 'cooldown' | 'charge_cooldown':
                    rest_of_data['Cooldown'][prop] = data

                case 'duration':
                    rest_of_data['Duration'][prop] = data

                case 'range' | 'distance' | 'radius' | 'time':
                    rest_of_data['Range'][prop] = data

                case 'damage' | 'bullet_damage' | 'tech_damage' | 'melee_damage' | 'fire_rate':
                    rest_of_data['Damage'][prop] = data

                case 'healing' | 'health':
                    rest_of_data['Health'][prop] = data

                case 'bullet_armor_up' | 'tech_armor_up':
                    rest_of_data['Buff'][prop] = data

                case 'slow' | 'tech_armor_down' | 'bullet_armor_down':
                    rest_of_data['Debuff'][prop] = data

                case 'cast':
                    rest_of_data['Cast'][prop] = data

                case 'move_speed':
                    rest_of_data['Move'][prop] = data

                case None | '':
                    rest_of_data['Other'][prop] = data
                case _:
                    raise Exception(f'Unhandled ability attr type "{attr_type}" on {prop} attribute')

        # Clear out any empty arrays
        cleared_data = {}
        for key, value in rest_of_data.items():
            if len(value) != 0:
                cleared_data[key] = value

        return cleared_data

    def _parse_upgrades(self):
        """Parse ability upgrades, filtering out internal properties when canonical variant exists."""
        parsed_upgrades = []
        raw_ability = self._get_raw_ability()
        raw_props = raw_ability.get('m_mapAbilityProperties', {})

        for index, upgrade in enumerate(self.ability['Upgrades']):
            # Remove internal duplicate properties (e.g., LaunchWindowCooldown when AbilityCooldown exists)
            upgrade = self._deduplicate_upgrade_props(upgrade, raw_props)

            # Description key includes t1, t2, and t3 denoting the upgrade tier
            desc_key = f'{self.ability["Key"]}_t{index + 1}_desc'

            # this key in particular is not accurate to the one in game
            ignore_desc_key = False
            if desc_key in self.DESC_KEY_IGNORE_LIST:
                ignore_desc_key = True

            if desc_key in self.localizations[self.language] and not ignore_desc_key:
                upgrade_desc = self._format_desc(desc_key, upgrade)

                # update localization file with formatted description
                self._update_localization(desc_key, upgrade_desc)
                upgrade['DescKey'] = desc_key

            parsed_upgrades.append(upgrade)

        return parsed_upgrades

    def _deduplicate_upgrade_props(self, upgrade, raw_props):
        """
        Remove internal properties from an upgrade when a canonical variant exists.

        Uses m_bCanSetTokenOverride to identify canonical (displayed) vs internal properties.
        When two properties have the same bonus value and CSS class, and one is marked
        as canonical (m_bCanSetTokenOverride=True), remove the internal one.
        """
        if not upgrade:
            return upgrade

        # Build lookup of (bonus_value, css_class) -> [prop_names]
        groups = defaultdict(list)

        for prop_name, bonus_value in upgrade.items():
            # Skip metadata keys
            if prop_name in {'DescKey', 'm_vecPropertyUpgrades'}:
                continue

            raw = raw_props.get(prop_name, {})
            css_class = raw.get('m_strCSSClass', '')
            # Group by (value, css_class) - properties modifying the same thing the same way
            # Convert bonus_value to string for hashing (handles dict values from scale data)
            bonus_key = str(bonus_value) if not isinstance(bonus_value, (str, int, float)) else bonus_value
            groups[(bonus_key, css_class)].append(prop_name)

        props_to_remove = set()
        for prop_names in groups.values():
            if len(prop_names) < 2:
                continue

            canonical = [p for p in prop_names if raw_props.get(p, {}).get('m_bCanSetTokenOverride') is True]
            internal = [p for p in prop_names if raw_props.get(p, {}).get('m_bCanSetTokenOverride') is not True]

            if canonical and internal:
                props_to_remove.update(internal)

        return {k: v for k, v in upgrade.items() if k not in props_to_remove}

    def _get_uom(self, attr, value):
        """
        Extract unit of measurement for an attribute, either using the *[attr]_postfix* localization
        key, or if none exists, by checking the string value

        Example - If attribute has no localization key, but value is '53s'. Returns 's'
        """
        localized_key = f'{attr}_postfix'

        if localized_key in self.localizations[self.language]:
            return self._get_localized_string(localized_key)

        # Sometimes the uom is attached to the end of the value
        unit = ''
        if value.endswith('m'):
            unit = 'm'

        if value.endswith('s'):
            unit = 's'

        return unit

    def _get_ability_display_name(self, attr):
        """
        Returns localized string for the input attr, using '[attr]_label'

        For some edge cases, the localization key does not match this pattern
        and we defer to an override
        """
        localized_key = f'{attr}_label'
        if localized_key not in self.localizations[self.language]:
            return None

        return self._get_localized_string(localized_key)

    def _get_raw_ability_attr(self, attr_key):
        return self._get_raw_ability()['m_mapAbilityProperties'].get(attr_key)

    @staticmethod
    def _is_hidden_prop(raw_attr):
        """
        Whether the game hides this attribute from its ability tooltip. Hidden attributes are
        kept in the card data and flagged with `Hidden`, leaving it to the wiki to skip them or
        make an exception.
        """
        return bool(raw_attr and raw_attr.get('m_bIsHidden'))

    def _get_raw_ability(self):
        return self.abilities[self.ability_key]

    def _format_desc(self, desc_key, data):
        """Formats a localized descriptions with ability data

        Args:
            desc_key (string): key linking to the localized string in the localization data
            data (dict): a set of data for replacing variable names in the description
        """
        desc = self._get_localized_string(desc_key)

        # check all attributes in data, and see if they have a localization mapping
        overrides = {}
        for attr, value in data.items():
            raw_attr = self._get_raw_ability_attr(attr)
            if raw_attr is None:
                continue

            # if a token override is found, add it to the set of data for replacement
            token_override = raw_attr.get('m_strLocTokenOverride')
            if token_override is not None:
                overrides[token_override] = value

        # required variables to insert into the description
        format_vars = (
            self.ability,
            overrides,
            data,
            {'ability_key': self.ability_index},
            {'hero_name': self.hero['Name']},
            self.localizations[self.language],
        )

        formatted_desc = string_utils.format_description(desc, *format_vars)
        return formatted_desc

    def _get_localized_string(self, key, fallback=None):
        OVERRIDES = {
            'MoveSlowPercent_label': 'MovementSlow_label',
            'BonusHealthRegen_label': 'HealthRegen_label',
            'BarbedWireRadius_label': 'Radius_label',
            'BarbedWireDamagePerMeter_label': 'DamagePerMeter_label',
            'BuildUpDuration_label': 'BuildupDuration_label',
            'MeleeAttackSpeedBonus_label': 'NanoShadowMeleeAttackSpeedBonus_label',
            # capital "L" for some reason...
            'TechArmorDamageReduction_label': 'TechArmorDamageReduction_Label',
            'DamageAbsorb_label': 'DamageAbsorb_Label',
            'InvisRegen_label': 'InvisRegen_Label',
            'EvasionChance_label': 'EvasionChance_Label',
            'DelayBetweenShots_label': 'DelayBetweenShots_Label',
            'MissingHealthDamagePercentage_label': 'VenomMissingHealthDamagePercentage_label',
            'ability_doorman_bomb_explosion': 'ability_doorman_bomb_Explosion',
        }

        key = OVERRIDES.get(key, key)

        if key in self.localizations[self.language]:
            return self.localizations[self.language][key]

        # some keys use "_postvalue_label" on the end instead of "_label"
        if key.endswith('_label'):
            postvalue_key = key[:-6] + '_postvalue_label'
            if postvalue_key in self.localizations[self.language]:
                return self.localizations[self.language][postvalue_key]

        # Default to English if not found in current language
        if key in self.localizations['english']:
            return self.localizations['english'][key]

        # prevent repeat logging of the same missing key
        if self.language == 'english' and key not in self.not_found_localization_keys:
            logger.warning(f'No localized string for key {key}, using fallback instead')
            self.not_found_localization_keys.append(key)

        if fallback is not None:
            return fallback

        raise Exception(f'No localized string for key {key}')
