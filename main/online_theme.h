#pragma once
#include "online_state.h"
online_theme_t online_theme_load(void);
bool online_theme_save(online_theme_t theme);
online_idle_t online_idle_load(void);
bool online_idle_save(online_idle_t setting);
unsigned online_brightness_load(void);
bool online_brightness_save(unsigned percent);
bool online_overlay_load(void);
bool online_overlay_save(bool enabled);
bool online_cues_load(void);
bool online_cues_save(bool enabled);
unsigned online_volume_load(void);
bool online_volume_save(unsigned percent);
online_target_t online_target_load(void);
bool online_target_save(online_target_t target);
bool online_theme_link_load(void);
bool online_theme_link_save(bool enabled);
uint16_t online_theme_ag_mask_load(void);
bool online_theme_ag_mask_save(uint16_t mask);
uint32_t online_theme_map_load(void);
bool online_theme_map_save(uint32_t map);
bool online_secondary_load(online_secondary_t *out);
bool online_secondary_save(const online_secondary_t *cfg);
bool online_targets_load(online_targets_t *out);
bool online_targets_save(const online_targets_t *cfg);
