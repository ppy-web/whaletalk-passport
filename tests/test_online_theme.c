#include "online_theme.h"
#include "nvs.h"
#include <assert.h>
#include <stdio.h>
#include <string.h>

static bool present[12],fail_open,fail_read,fail_set,fail_commit;
static uint8_t stored[9],pending;
static uint16_t stored_u16,pending_u16;
static uint32_t stored_u32,pending_u32;
static online_secondary_t stored_blob,pending_blob;
static size_t stored_blob_size=sizeof(stored_blob);
static online_targets_t stored_targets,pending_targets;
static size_t stored_targets_size=sizeof(stored_targets);
static int pending_key;
static unsigned open_handles;
static int key_index(const char *key) {
    if(!strcmp(key,"theme"))return 0;
    if(!strcmp(key,"idle"))return 1;
    if(!strcmp(key,"brightness"))return 2;
    if(!strcmp(key,"overlay"))return 3;
    if(!strcmp(key,"cues"))return 4;
    if(!strcmp(key,"volume"))return 5;
    if(!strcmp(key,"target"))return 6;
    if(!strcmp(key,"theme_link"))return 7;
    if(!strcmp(key,"theme_ag"))return 8;
    if(!strcmp(key,"ag_cfg"))return 9;
    if(!strcmp(key,"theme_map"))return 10;
    if(!strcmp(key,"targets"))return 11;
    return -1;
}

esp_err_t nvs_open(const char *name,nvs_open_mode_t mode,nvs_handle_t *handle) {
    (void)mode;
    if(fail_open || strcmp(name,"dsh_voice"))return ESP_FAIL;
    *handle=++open_handles;return ESP_OK;
}
esp_err_t nvs_get_u8(nvs_handle_t handle,const char *key,uint8_t *value) {
    assert(handle && open_handles);
    int index=key_index(key);
    if(index<0 || index>=8 || !present[index])return ESP_FAIL;
    *value=stored[index];return ESP_OK;
}
esp_err_t nvs_set_u8(nvs_handle_t handle,const char *key,uint8_t value) {
    assert(handle && open_handles);
    pending_key=key_index(key);
    if(fail_set || pending_key<0 || pending_key>=8)return ESP_FAIL;
    pending=value;return ESP_OK;
}
esp_err_t nvs_get_u16(nvs_handle_t handle,const char *key,uint16_t *value) {
    assert(handle && open_handles);
    int index=key_index(key);
    if(index!=8 || !present[index])return ESP_FAIL;
    *value=stored_u16;return ESP_OK;
}
esp_err_t nvs_set_u16(nvs_handle_t handle,const char *key,uint16_t value) {
    assert(handle && open_handles);
    pending_key=key_index(key);
    if(fail_set || pending_key!=8)return ESP_FAIL;
    pending_u16=value;return ESP_OK;
}
esp_err_t nvs_get_u32(nvs_handle_t handle,const char *key,uint32_t *value) {
    assert(handle && open_handles);
    int index=key_index(key);
    if(index!=10 || !present[index])return ESP_ERR_NVS_NOT_FOUND;
    *value=stored_u32;return ESP_OK;
}
esp_err_t nvs_set_u32(nvs_handle_t handle,const char *key,uint32_t value) {
    assert(handle && open_handles);
    pending_key=key_index(key);
    if(fail_set || pending_key!=10)return ESP_FAIL;
    pending_u32=value;return ESP_OK;
}
esp_err_t nvs_get_blob(nvs_handle_t handle,const char *key,void *out,size_t *size) {
    assert(handle && open_handles);
    if(fail_read)return ESP_FAIL;
    int index=key_index(key);
    if(index==9 && present[9]) {
        if(*size<stored_blob_size){*size=stored_blob_size;return ESP_ERR_NVS_INVALID_LENGTH;}
        memcpy(out,&stored_blob,stored_blob_size);*size=stored_blob_size;return ESP_OK;
    }
    if(index==11 && present[11]) {
        if(*size<stored_targets_size){*size=stored_targets_size;return ESP_ERR_NVS_INVALID_LENGTH;}
        memcpy(out,&stored_targets,stored_targets_size);*size=stored_targets_size;return ESP_OK;
    }
    return ESP_ERR_NVS_NOT_FOUND;
}
esp_err_t nvs_set_blob(nvs_handle_t handle,const char *key,const void *data,size_t size) {
    assert(handle && open_handles);
    pending_key=key_index(key);
    if(fail_set)return ESP_FAIL;
    if(pending_key==9 && size==sizeof(pending_blob)){memcpy(&pending_blob,data,size);return ESP_OK;}
    if(pending_key==11 && size==sizeof(pending_targets)){memcpy(&pending_targets,data,size);return ESP_OK;}
    return ESP_FAIL;
}
esp_err_t nvs_commit(nvs_handle_t handle) {
    assert(handle && open_handles);
    if(fail_commit)return ESP_FAIL;
    if(pending_key==8)stored_u16=pending_u16;
    else if(pending_key==10)stored_u32=pending_u32;
    else if(pending_key==9){stored_blob=pending_blob;stored_blob_size=sizeof(stored_blob);}
    else if(pending_key==11){stored_targets=pending_targets;stored_targets_size=sizeof(stored_targets);}
    else stored[pending_key]=pending;
    present[pending_key]=true;return ESP_OK;
}
void nvs_close(nvs_handle_t handle) { assert(handle && open_handles);open_handles--; }

int main(void) {
    assert(online_theme_load()==ONLINE_THEME_WHALE);
    stored[0]=1;present[0]=true;
    assert(online_theme_load()==ONLINE_THEME_WHALE);
    assert(!online_theme_save((online_theme_t)1));
    assert(online_theme_save(ONLINE_THEME_WHALE_MAID));
    assert(online_theme_load()==ONLINE_THEME_WHALE_MAID);
    assert(online_theme_save(ONLINE_THEME_CLAUDE));
    assert(online_theme_load()==ONLINE_THEME_CLAUDE);
    assert(online_theme_save(ONLINE_THEME_CHATGPT));
    assert(online_theme_load()==ONLINE_THEME_CHATGPT);
    assert(online_theme_save(ONLINE_THEME_HAKIMI));
    assert(online_theme_load()==ONLINE_THEME_HAKIMI);
    assert(online_theme_save(ONLINE_THEME_BACKGROUND_ONLY));
    assert(online_theme_load()==ONLINE_THEME_BACKGROUND_ONLY);
    assert(!online_theme_save(ONLINE_THEME_COUNT));
    assert(online_theme_load()==ONLINE_THEME_BACKGROUND_ONLY);
    assert(online_theme_save(ONLINE_THEME_WHALE));
    assert(online_theme_load()==ONLINE_THEME_WHALE);
    fail_commit=true;
    assert(!online_theme_save(ONLINE_THEME_CLAUDE));
    assert(online_theme_load()==ONLINE_THEME_WHALE);
    fail_commit=false;fail_set=true;
    assert(!online_theme_save(ONLINE_THEME_WHALE_MAID));
    assert(online_theme_load()==ONLINE_THEME_WHALE);
    fail_set=false;fail_open=true;
    assert(!online_theme_save(ONLINE_THEME_WHALE_MAID));
    assert(online_theme_load()==ONLINE_THEME_WHALE);
    fail_open=false;stored[0]=255;present[0]=true;
    assert(online_theme_load()==ONLINE_THEME_WHALE);
    assert(!online_theme_save((online_theme_t)255));
    assert(online_idle_load()==ONLINE_IDLE_1_MIN);
    assert(online_theme_save(ONLINE_THEME_WHALE_MAID));
    for(unsigned i=0;i<=ONLINE_IDLE_NEVER;i++) {
        assert(online_idle_save((online_idle_t)i));
        assert(online_idle_load()==(online_idle_t)i);
        assert(online_theme_load()==ONLINE_THEME_WHALE_MAID);
    }
    assert(online_theme_save(ONLINE_THEME_WHALE));
    assert(online_idle_load()==ONLINE_IDLE_NEVER);
    fail_commit=true;assert(!online_idle_save(ONLINE_IDLE_3_MIN));
    assert(online_idle_load()==ONLINE_IDLE_NEVER);
    fail_commit=false;fail_set=true;assert(!online_idle_save(ONLINE_IDLE_3_MIN));
    assert(online_idle_load()==ONLINE_IDLE_NEVER);
    fail_set=false;fail_open=true;assert(!online_idle_save(ONLINE_IDLE_3_MIN));
    assert(online_idle_load()==ONLINE_IDLE_1_MIN);
    fail_open=false;stored[1]=255;present[1]=true;
    assert(online_idle_load()==ONLINE_IDLE_1_MIN);
    assert(!online_idle_save((online_idle_t)255));
    assert(online_brightness_load()==100);
    const unsigned levels[]={25,50,75,100};
    for(unsigned n=0;n<4;n++) {
        assert(online_brightness_save(levels[n]));assert(online_brightness_load()==levels[n]);
        assert(online_theme_load()==ONLINE_THEME_WHALE && online_idle_load()==ONLINE_IDLE_1_MIN);
    }
    fail_commit=true;assert(!online_brightness_save(25));assert(online_brightness_load()==100);
    fail_commit=false;fail_set=true;assert(!online_brightness_save(50));assert(online_brightness_load()==100);
    fail_set=false;fail_open=true;assert(!online_brightness_save(75));assert(online_brightness_load()==100);
    fail_open=false;stored[2]=0;present[2]=true;assert(online_brightness_load()==100);
    assert(!online_brightness_save(0) && !online_brightness_save(101));
    assert(online_overlay_load());
    assert(online_overlay_save(false) && !online_overlay_load());
    fail_commit=true;assert(!online_overlay_save(true) && !online_overlay_load());
    fail_commit=false;assert(online_overlay_save(true) && online_overlay_load());
    stored[3]=255;assert(online_overlay_load());
    assert(online_cues_load());
    assert(online_cues_save(false) && !online_cues_load());
    fail_set=true;assert(!online_cues_save(true) && !online_cues_load());fail_set=false;
    fail_commit=true;assert(!online_cues_save(true) && !online_cues_load());fail_commit=false;
    assert(online_cues_save(true) && online_cues_load());
    stored[4]=255;assert(online_cues_load());
    fail_open=true;assert(online_cues_load() && !online_cues_save(false));fail_open=false;
    assert(online_volume_load()==ONLINE_VOLUME_DEFAULT);
    assert(online_volume_save(0) && online_volume_load()==0);
    fail_commit=true;
    assert(!online_volume_save(90) && online_volume_load()==0);
    fail_commit=false;
    assert(online_volume_save(90) && online_volume_load()==90);
    assert(!online_volume_save(42) && online_volume_load()==90);
    stored[5]=255;
    assert(online_volume_load()==ONLINE_VOLUME_DEFAULT);
    assert(online_target_load()==ONLINE_TARGET_DSH);
    assert(online_target_save(ONLINE_TARGET_ANTIGRAVITY) && online_target_load()==ONLINE_TARGET_ANTIGRAVITY);
    assert(!online_target_save(ONLINE_TARGET_COUNT));
    assert(!online_theme_link_load());
    assert(online_theme_link_save(true) && online_theme_link_load());
    assert(online_theme_ag_mask_load()==0);
    assert(online_theme_ag_mask_save(0xFFFFu));
    assert(online_theme_ag_mask_load()==online_theme_mask_sanitize(0xFFFFu));
    online_secondary_t sec={0};
    assert(online_secondary_load(&sec) && !sec.enabled && sec.port==3102 && sec.follow_ip && sec.follow_token);
    sec.enabled=1;sec.follow_ip=0;strcpy(sec.ip,"192.168.1.99");sec.follow_token=0;strcpy(sec.token,"4321");
    assert(online_secondary_save(&sec));
    online_secondary_t loaded={0};
    assert(online_secondary_load(&loaded) && loaded.enabled && !strcmp(loaded.ip,"192.168.1.99") && !strcmp(loaded.token,"4321"));
    fail_commit=true;
    loaded.port=3109;
    assert(!online_secondary_save(&loaded));
    fail_commit=false;
    assert(online_secondary_load(&loaded) && loaded.port==3102);
    /* Legacy ag_cfg and theme_ag automatically seed targets / theme_map before explicit save. */
    online_targets_t migrated={0};
    assert(online_targets_load(&migrated));
    assert(migrated.items[0].enabled && migrated.items[0].port==3102 && !strcmp(migrated.items[0].ip,"192.168.1.99"));
    assert(!migrated.items[1].enabled && migrated.items[1].port==3103);
    assert(!migrated.items[2].enabled && migrated.items[2].port==3104);
    assert(online_theme_map_get(online_theme_map_load(),ONLINE_THEME_HAKIMI)==ONLINE_TARGET_ANTIGRAVITY);

    migrated.items[1].enabled=1;migrated.items[2].enabled=1;
    assert(online_targets_save(&migrated));
    uint32_t new_map=online_theme_map_set(0,ONLINE_THEME_CLAUDE,ONLINE_TARGET_CLAUDE);
    new_map=online_theme_map_set(new_map,ONLINE_THEME_CHATGPT,ONLINE_TARGET_CODEX);
    assert(online_theme_map_save(new_map));
    online_targets_t loaded_targets={0};
    assert(online_targets_load(&loaded_targets) && loaded_targets.items[1].enabled && loaded_targets.items[2].enabled);
    assert(online_theme_map_get(online_theme_map_load(),ONLINE_THEME_CLAUDE)==ONLINE_TARGET_CLAUDE);
    assert(online_theme_map_get(online_theme_map_load(),ONLINE_THEME_CHATGPT)==ONLINE_TARGET_CODEX);
    assert(!open_handles);
    puts("Theme persistence, fallback, failure handling and handle cleanup: PASS");
}
