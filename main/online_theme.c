#include "online_theme.h"
#include "nvs.h"
#include <string.h>

unsigned online_volume_load(void) {
    nvs_handle_t handle;
    uint8_t value=ONLINE_VOLUME_DEFAULT;
    if(nvs_open("dsh_voice",NVS_READONLY,&handle)==ESP_OK) {
        if(nvs_get_u8(handle,"volume",&value)!=ESP_OK)value=ONLINE_VOLUME_DEFAULT;
        nvs_close(handle);
    }
    return online_volume_normalize(value);
}

bool online_volume_save(unsigned percent) {
    if(percent!=online_volume_normalize(percent))return false;
    nvs_handle_t handle;
    if(nvs_open("dsh_voice",NVS_READWRITE,&handle)!=ESP_OK)return false;
    esp_err_t result=nvs_set_u8(handle,"volume",(uint8_t)percent);
    if(result==ESP_OK)result=nvs_commit(handle);
    nvs_close(handle);
    return result==ESP_OK;
}

bool online_cues_load(void) {
    nvs_handle_t handle;uint8_t value=1;
    if(nvs_open("dsh_voice",NVS_READONLY,&handle)==ESP_OK) {
        if(nvs_get_u8(handle,"cues",&value)!=ESP_OK || value>1)value=1;
        nvs_close(handle);
    }
    return value!=0;
}
bool online_cues_save(bool enabled) {
    nvs_handle_t handle;
    if(nvs_open("dsh_voice",NVS_READWRITE,&handle)!=ESP_OK)return false;
    esp_err_t result=nvs_set_u8(handle,"cues",enabled?1:0);
    if(result==ESP_OK)result=nvs_commit(handle);
    nvs_close(handle);return result==ESP_OK;
}

bool online_overlay_load(void) {
    nvs_handle_t handle;uint8_t value=1;
    if(nvs_open("dsh_voice",NVS_READONLY,&handle)==ESP_OK) {
        if(nvs_get_u8(handle,"overlay",&value)!=ESP_OK || value>1)value=1;
        nvs_close(handle);
    }
    return value!=0;
}
bool online_overlay_save(bool enabled) {
    nvs_handle_t handle;
    if(nvs_open("dsh_voice",NVS_READWRITE,&handle)!=ESP_OK)return false;
    esp_err_t result=nvs_set_u8(handle,"overlay",enabled?1:0);
    if(result==ESP_OK)result=nvs_commit(handle);
    nvs_close(handle);return result==ESP_OK;
}

unsigned online_brightness_load(void) {
    nvs_handle_t handle;uint8_t value=100;
    if(nvs_open("dsh_voice",NVS_READONLY,&handle)==ESP_OK) {
        if(nvs_get_u8(handle,"brightness",&value)!=ESP_OK)value=100;
        nvs_close(handle);
    }
    return online_brightness_normalize(value);
}
bool online_brightness_save(unsigned percent) {
    if(percent!=online_brightness_normalize(percent))return false;
    nvs_handle_t handle;
    if(nvs_open("dsh_voice",NVS_READWRITE,&handle)!=ESP_OK)return false;
    esp_err_t result=nvs_set_u8(handle,"brightness",(uint8_t)percent);
    if(result==ESP_OK)result=nvs_commit(handle);
    nvs_close(handle);return result==ESP_OK;
}

online_idle_t online_idle_load(void) {
    nvs_handle_t handle;
    uint8_t value=ONLINE_IDLE_1_MIN;
    if(nvs_open("dsh_voice",NVS_READONLY,&handle)==ESP_OK) {
        if(nvs_get_u8(handle,"idle",&value)!=ESP_OK)value=ONLINE_IDLE_1_MIN;
        nvs_close(handle);
    }
    return online_idle_normalize(value);
}

bool online_idle_save(online_idle_t setting) {
    if((unsigned)setting>ONLINE_IDLE_NEVER)return false;
    nvs_handle_t handle;
    if(nvs_open("dsh_voice",NVS_READWRITE,&handle)!=ESP_OK)return false;
    esp_err_t result=nvs_set_u8(handle,"idle",(uint8_t)setting);
    if(result==ESP_OK)result=nvs_commit(handle);
    nvs_close(handle);
    return result==ESP_OK;
}

online_theme_t online_theme_load(void) {
    nvs_handle_t handle;
    uint8_t value=ONLINE_THEME_WHALE;
    if(nvs_open("dsh_voice",NVS_READONLY,&handle)==ESP_OK) {
        if(nvs_get_u8(handle,"theme",&value)!=ESP_OK)value=ONLINE_THEME_WHALE;
        nvs_close(handle);
    }
    return online_theme_normalize(value);
}

bool online_theme_save(online_theme_t theme) {
    if(online_theme_normalize((unsigned)theme)!=theme)return false;
    nvs_handle_t handle;
    if(nvs_open("dsh_voice",NVS_READWRITE,&handle)!=ESP_OK)return false;
    esp_err_t result=nvs_set_u8(handle,"theme",(uint8_t)theme);
    if(result==ESP_OK)result=nvs_commit(handle);
    nvs_close(handle);
    return result==ESP_OK;
}

online_target_t online_target_load(void) {
    nvs_handle_t handle;uint8_t value=ONLINE_TARGET_DSH;
    if(nvs_open("dsh_voice",NVS_READONLY,&handle)==ESP_OK) {
        if(nvs_get_u8(handle,"target",&value)!=ESP_OK)value=ONLINE_TARGET_DSH;
        nvs_close(handle);
    }
    return online_target_normalize(value);
}

bool online_target_save(online_target_t target) {
    if(online_target_normalize((unsigned)target)!=target)return false;
    nvs_handle_t handle;
    if(nvs_open("dsh_voice",NVS_READWRITE,&handle)!=ESP_OK)return false;
    esp_err_t result=nvs_set_u8(handle,"target",(uint8_t)target);
    if(result==ESP_OK)result=nvs_commit(handle);
    nvs_close(handle);
    return result==ESP_OK;
}

bool online_theme_link_load(void) {
    nvs_handle_t handle;uint8_t value=0;
    if(nvs_open("dsh_voice",NVS_READONLY,&handle)==ESP_OK) {
        if(nvs_get_u8(handle,"theme_link",&value)!=ESP_OK || value>1)value=0;
        nvs_close(handle);
    }
    return value!=0;
}

bool online_theme_link_save(bool enabled) {
    nvs_handle_t handle;
    if(nvs_open("dsh_voice",NVS_READWRITE,&handle)!=ESP_OK)return false;
    esp_err_t result=nvs_set_u8(handle,"theme_link",enabled?1:0);
    if(result==ESP_OK)result=nvs_commit(handle);
    nvs_close(handle);
    return result==ESP_OK;
}

uint16_t online_theme_ag_mask_load(void) {
    nvs_handle_t handle;uint16_t value=0;
    if(nvs_open("dsh_voice",NVS_READONLY,&handle)==ESP_OK) {
        if(nvs_get_u16(handle,"theme_ag",&value)!=ESP_OK)value=0;
        nvs_close(handle);
    }
    return online_theme_mask_sanitize(value);
}

bool online_theme_ag_mask_save(uint16_t mask) {
    uint16_t clean=online_theme_mask_sanitize(mask);
    nvs_handle_t handle;
    if(nvs_open("dsh_voice",NVS_READWRITE,&handle)!=ESP_OK)return false;
    esp_err_t result=nvs_set_u16(handle,"theme_ag",clean);
    if(result==ESP_OK)result=nvs_commit(handle);
    nvs_close(handle);
    return result==ESP_OK;
}

static void secondary_defaults(online_secondary_t *out) {
    memset(out,0,sizeof(*out));
    out->version=1;
    out->follow_ip=1;
    out->follow_token=1;
    out->port=3102;
}

bool online_secondary_load(online_secondary_t *out) {
    if(!out)return false;
    secondary_defaults(out);
    nvs_handle_t handle;
    esp_err_t err=nvs_open("dsh_voice",NVS_READONLY,&handle);
    if(err==ESP_ERR_NVS_NOT_FOUND)return true;
    if(err!=ESP_OK)return false;
    online_secondary_t stored={0};size_t size=sizeof(stored);
    err=nvs_get_blob(handle,"ag_cfg",&stored,&size);
    nvs_close(handle);
    if(err==ESP_ERR_NVS_NOT_FOUND || err==ESP_ERR_NVS_INVALID_LENGTH || err==ESP_ERR_NVS_TYPE_MISMATCH)
        return true;
    if(err!=ESP_OK)return false;
    if(size==sizeof(stored) && online_secondary_valid(&stored)) {
        *out=stored;
    }
    memset(&stored,0,sizeof(stored));
    return true;
}

bool online_secondary_save(const online_secondary_t *cfg) {
    if(!online_secondary_valid(cfg))return false;
    nvs_handle_t handle;
    if(nvs_open("dsh_voice",NVS_READWRITE,&handle)!=ESP_OK)return false;
    esp_err_t result=nvs_set_blob(handle,"ag_cfg",cfg,sizeof(*cfg));
    if(result==ESP_OK)result=nvs_commit(handle);
    nvs_close(handle);
    return result==ESP_OK;
}

uint32_t online_theme_map_load(void) {
    nvs_handle_t handle;uint32_t value=0;
    esp_err_t err=nvs_open("dsh_voice",NVS_READONLY,&handle);
    if(err==ESP_OK) {
        err=nvs_get_u32(handle,"theme_map",&value);
        nvs_close(handle);
        if(err==ESP_OK)return online_theme_map_sanitize(value);
    }
    return online_theme_map_from_legacy_mask(online_theme_ag_mask_load());
}

bool online_theme_map_save(uint32_t map) {
    uint32_t clean=online_theme_map_sanitize(map);
    nvs_handle_t handle;
    if(nvs_open("dsh_voice",NVS_READWRITE,&handle)!=ESP_OK)return false;
    esp_err_t result=nvs_set_u32(handle,"theme_map",clean);
    if(result==ESP_OK)result=nvs_commit(handle);
    nvs_close(handle);
    return result==ESP_OK;
}

bool online_targets_load(online_targets_t *out) {
    if(!out)return false;
    online_targets_defaults(out);
    nvs_handle_t handle;
    esp_err_t err=nvs_open("dsh_voice",NVS_READONLY,&handle);
    if(err==ESP_ERR_NVS_NOT_FOUND)return true;
    if(err!=ESP_OK)return false;
    online_targets_t stored={0};size_t size=sizeof(stored);
    err=nvs_get_blob(handle,"targets",&stored,&size);
    nvs_close(handle);
    if(err==ESP_OK) {
        if(size==sizeof(stored) && online_targets_valid(&stored))*out=stored;
        memset(&stored,0,sizeof(stored));
        return true;
    }
    memset(&stored,0,sizeof(stored));
    if(err!=ESP_ERR_NVS_NOT_FOUND && err!=ESP_ERR_NVS_INVALID_LENGTH && err!=ESP_ERR_NVS_TYPE_MISMATCH)
        return false;
    online_secondary_t legacy={0};
    if(!online_secondary_load(&legacy))return false;
    if(legacy.enabled)out->items[0]=legacy;
    memset(&legacy,0,sizeof(legacy));
    return true;
}

bool online_targets_save(const online_targets_t *cfg) {
    if(!online_targets_valid(cfg))return false;
    nvs_handle_t handle;
    if(nvs_open("dsh_voice",NVS_READWRITE,&handle)!=ESP_OK)return false;
    esp_err_t result=nvs_set_blob(handle,"targets",cfg,sizeof(*cfg));
    if(result==ESP_OK)result=nvs_commit(handle);
    nvs_close(handle);
    return result==ESP_OK;
}
