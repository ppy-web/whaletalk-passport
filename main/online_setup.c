#include "online_setup.h"
#include "online_setup_scan.h"
#include "online_profiles.h"
#include "online_onboarding.h"
#include "online_theme.h"
#include "online_background.h"
#include "whale_band.h"
#include "whale_backgrounds.h"
#include "esp_http_server.h"
#include "esp_wifi.h"
#include "esp_random.h"
#include "esp_mac.h"
#include "esp_system.h"
#include "esp_timer.h"
#include "esp_log.h"
#include "nvs.h"
#include "cJSON.h"
#include <stdio.h>
#include <string.h>
#include <stdlib.h>
static char nonce[33];
static bool saved;
static esp_timer_handle_t reboot_timer;
bool online_load_config(online_config_t *c) {
    nvs_handle_t n;memset(c,0,sizeof(*c));
    if(nvs_open("dsh_voice",NVS_READWRITE,&n)!=ESP_OK) return false;
    uint8_t setup=0; nvs_get_u8(n,"setup",&setup);
    if(setup) { nvs_erase_key(n,"setup"); nvs_commit(n); }
    nvs_close(n);
    return !setup && online_profile_current(c);
}
static void reboot(void *arg) { (void)arg;esp_restart(); }
#define NETWORK_LIMIT 32
static wifi_ap_record_t nearby[NETWORK_LIMIT];
static uint16_t nearby_count;
static bool scan_ok;
static bool setup_authorized(httpd_req_t *r) {
    char provided[40];
    return httpd_req_get_hdr_value_str(r,"X-Setup-Nonce",provided,sizeof(provided))==ESP_OK && !strcmp(provided,nonce);
}
static esp_err_t networks(httpd_req_t *r) {
    cJSON *j=cJSON_CreateObject(),*list=cJSON_AddArrayToObject(j,"networks");
    cJSON_AddBoolToObject(j,"scanned",scan_ok);
    for(unsigned i=0;i<nearby_count;i++) {
        const char *ssid=(const char *)nearby[i].ssid;if(!*ssid)continue;
        bool duplicate=false;
        for(unsigned k=0;k<i;k++)if(!strcmp((const char *)nearby[k].ssid,ssid))duplicate=true;
        if(duplicate)continue;
        cJSON *item=cJSON_CreateObject();cJSON_AddStringToObject(item,"ssid",ssid);
        cJSON_AddNumberToObject(item,"rssi",nearby[i].rssi);
        cJSON_AddBoolToObject(item,"secure",nearby[i].authmode!=WIFI_AUTH_OPEN);cJSON_AddItemToArray(list,item);
    }
    char *raw=cJSON_PrintUnformatted(j);cJSON_Delete(j);
    if(!raw)return httpd_resp_send_err(r,HTTPD_500_INTERNAL_SERVER_ERROR,"读取列表失败");
    httpd_resp_set_type(r,"application/json; charset=utf-8");httpd_resp_set_hdr(r,"Cache-Control","no-store");
    esp_err_t e=httpd_resp_sendstr(r,raw);free(raw);return e;
}
static esp_err_t rescan(httpd_req_t *r) {
    if(!setup_authorized(r))return httpd_resp_send_err(r,HTTPD_403_FORBIDDEN,"请重新打开配置页");
    if(saved)return httpd_resp_send_err(r,HTTPD_400_BAD_REQUEST,"配置已保存，设备即将重启");
    /* HTTP handlers run serially: no extra worker stack or shared-list race.
       APSTA keeps the setup hotspot active while scanning the other channels. */
    nearby_count=NETWORK_LIMIT;
    scan_ok=online_setup_scan(nearby,&nearby_count)==ESP_OK;
    return networks(r);
}
extern const unsigned char setup_page_start[] asm("_binary_setup_page_html_gz_start");
extern const unsigned char setup_page_end[] asm("_binary_setup_page_html_gz_end");
static online_config_t previous;
static bool has_previous;
static online_targets_t previous_targets;
static bool previous_theme_link;
static uint32_t previous_theme_map;
static bool uploaded_background;
static char hotspot_ssid[33];
extern const unsigned char appearance_start[] asm("_binary_appearance_page_html_gz_start");
extern const unsigned char appearance_end[] asm("_binary_appearance_page_html_gz_end");
extern const unsigned char background_js_start[] asm("_binary_background_image_js_gz_start");
extern const unsigned char background_js_end[] asm("_binary_background_image_js_gz_end");
static esp_err_t send_gzip(httpd_req_t *r,const unsigned char *data,size_t length) {
    httpd_resp_set_hdr(r,"Content-Encoding","gzip");
    return httpd_resp_send(r,(const char *)data,length);
}
static esp_err_t send_page(httpd_req_t *r,const unsigned char *data,size_t length) {
    httpd_resp_set_type(r,"text/html; charset=utf-8");
    httpd_resp_set_hdr(r,"Cache-Control","no-store");
    httpd_resp_set_hdr(r,"X-Frame-Options","DENY");
    return send_gzip(r,data,length);
}
static esp_err_t appearance(httpd_req_t *r) {
    return send_page(r,appearance_start,appearance_end-appearance_start);
}
static esp_err_t background_js(httpd_req_t *r) {
    httpd_resp_set_type(r,"text/javascript; charset=utf-8");
    return send_gzip(r,background_js_start,background_js_end-background_js_start);
}
static bool write_bmp_chunk(void *context,const uint8_t *data,size_t length) {
    return httpd_resp_send_chunk(context,(const char *)data,length)==ESP_OK;
}
static esp_err_t send_background_preview(httpd_req_t *r,online_background_t preset) {
    const lv_image_dsc_t *image=whale_backgrounds[preset];
    struct {
        whale_band_workspace_t workspace;
        uint8_t rows[];
    } *scratch=malloc(sizeof(*scratch)+WHALE_BAND_ROWS*image->header.w);
    if(!scratch)return httpd_resp_send_err(r,HTTPD_500_INTERNAL_SERVER_ERROR,"内存不足，请重试");
    httpd_resp_set_type(r,"image/bmp");
    bool sent=whale_background_write_bmp(image->data,image->data_size,image->header.w,image->header.h,
        scratch->rows,&scratch->workspace,write_bmp_chunk,r);
    free(scratch);
    return sent?httpd_resp_send_chunk(r,NULL,0):ESP_FAIL;
}
static esp_err_t day_night_preview(httpd_req_t *r) {
    /* Keep the existing image URLs. Browsers use the response's BMP content type. */
    bool night=!strcmp(r->uri,"/background-night.png");
    return send_background_preview(r,night?ONLINE_BACKGROUND_NIGHT:ONLINE_BACKGROUND_DAY);
}
static esp_err_t seasonal_preview(httpd_req_t *r) {
    char query[24],value[2];
    if(httpd_req_get_url_query_str(r,query,sizeof(query))!=ESP_OK ||
       httpd_query_key_value(query,"id",value,sizeof(value))!=ESP_OK ||
       value[0]<'0'+ONLINE_BACKGROUND_SPRING || value[0]>'0'+ONLINE_BACKGROUND_WINTER)
        return httpd_resp_send_err(r,HTTPD_404_NOT_FOUND,"背景不存在");
    return send_background_preview(r,value[0]-'0');
}
static esp_err_t background_upload(httpd_req_t *r) {
    if(!setup_authorized(r))return httpd_resp_send_err(r,HTTPD_403_FORBIDDEN,"请重新打开配置页");
    if(saved || r->content_len!=ONLINE_BG_BYTES)return httpd_resp_send_err(r,HTTPD_400_BAD_REQUEST,"背景格式或大小无效");
    uint8_t *body=malloc(ONLINE_BG_BYTES);
    if(!body)return httpd_resp_send_err(r,HTTPD_500_INTERNAL_SERVER_ERROR,"内存不足，请重试");
    size_t used=0;
    while(used<ONLINE_BG_BYTES) {
        int count=httpd_req_recv(r,(char *)body+used,ONLINE_BG_BYTES-used);
        if(count<=0){free(body);return httpd_resp_send_err(r,HTTPD_400_BAD_REQUEST,"上传中断，请重试");}
        used+=(size_t)count;
    }
    bool valid=online_background_valid(body,used);
    bool stored=valid && online_background_store(body,used);free(body);
    if(!valid)return httpd_resp_send_err(r,HTTPD_400_BAD_REQUEST,"背景格式无效");
    if(!stored)return httpd_resp_send_err(r,HTTPD_500_INTERNAL_SERVER_ERROR,"保存失败，原背景和配网信息保留");
    uploaded_background=true;
    httpd_resp_set_type(r,"text/plain; charset=utf-8");
    return httpd_resp_sendstr(r,"背景已上传");
}
static esp_err_t background_apply(httpd_req_t *r) {
    if(!setup_authorized(r))return httpd_resp_send_err(r,HTTPD_403_FORBIDDEN,"请重新打开配置页");
    if(saved || r->content_len<=0 || r->content_len>64)return httpd_resp_send_err(r,HTTPD_400_BAD_REQUEST,"选择无效");
    char body[65];size_t used=0;
    while(used<(size_t)r->content_len) {
        int count=httpd_req_recv(r,body+used,r->content_len-used);
        if(count<=0)return ESP_FAIL;
        used+=(size_t)count;
    }
    body[used]=0;cJSON *json=cJSON_ParseWithOpts(body,NULL,true),*value=cJSON_GetObjectItemCaseSensitive(json,"background");
    int choice=cJSON_IsNumber(value)?value->valueint:-1;
    bool valid=cJSON_IsNumber(value) && value->valuedouble==choice && choice>=0 && choice<ONLINE_BACKGROUND_COUNT &&
        (choice!=ONLINE_BACKGROUND_CUSTOM || uploaded_background || online_background_custom_available());
    cJSON_Delete(json);
    if(!valid)return httpd_resp_send_err(r,HTTPD_400_BAD_REQUEST,"请先上传自定义背景或选择其他选项");
    if(!online_background_save((online_background_t)choice))return httpd_resp_send_err(r,HTTPD_500_INTERNAL_SERVER_ERROR,"背景未保存，请重试");
    saved=true;httpd_resp_set_type(r,"text/plain; charset=utf-8");
    httpd_resp_sendstr(r,has_previous?"背景已保存，设备即将重启并沿用原连接信息。":"背景已保存，设备重启后可继续配置连接。");
    esp_timer_start_once(reboot_timer,1500000);return ESP_OK;
}
static esp_err_t home(httpd_req_t *r) {
    return send_page(r,setup_page_start,setup_page_end-setup_page_start);
}
static const char *const target_keys[ONLINE_EXTRA_TARGET_COUNT]={"antigravity","claude","codex"};
static void add_target_json(cJSON *parent,const char *key,const online_secondary_t *item,unsigned default_port) {
    cJSON *obj=cJSON_AddObjectToObject(parent,key);
    cJSON_AddBoolToObject(obj,"enabled",item->enabled!=0);
    cJSON_AddBoolToObject(obj,"followIp",item->follow_ip!=0);
    cJSON_AddBoolToObject(obj,"followToken",item->follow_token!=0);
    cJSON_AddStringToObject(obj,"ip",item->ip);
    cJSON_AddNumberToObject(obj,"port",item->port?item->port:default_port);
    cJSON_AddBoolToObject(obj,"tokenSet",item->token[0]!='\0');
}
static esp_err_t current(httpd_req_t *r) {
    cJSON *j=cJSON_CreateObject();
    cJSON_AddStringToObject(j,"nonce",nonce);
    cJSON_AddBoolToObject(j,"configured",has_previous);
    cJSON_AddNumberToObject(j,"background",online_background_load());
    cJSON_AddBoolToObject(j,"customBackground",uploaded_background || online_background_custom_available());
    cJSON_AddNumberToObject(j,"target",online_target_load());
    cJSON_AddBoolToObject(j,"themeLink",previous_theme_link);
    cJSON_AddNumberToObject(j,"themeMap",(double)previous_theme_map);
    add_target_json(j,"antigravity",&previous_targets.items[0],3102);
    cJSON *targets_obj=cJSON_AddObjectToObject(j,"targets");
    for(unsigned i=0;i<ONLINE_EXTRA_TARGET_COUNT;i++)
        add_target_json(targets_obj,target_keys[i],&previous_targets.items[i],3102+i);
    if(has_previous) {
        cJSON_AddStringToObject(j,"ssid",previous.ssid);
        char ip[64]={0};unsigned port=3101;
        if(online_url_extract_host_port(previous.url,ip,sizeof(ip),&port)) {
            cJSON_AddStringToObject(j,"ip",ip);
            cJSON_AddNumberToObject(j,"port",port);
        } else {
            cJSON_AddStringToObject(j,"ip","");
            cJSON_AddNumberToObject(j,"port",3101);
        }
    }
    char *raw=cJSON_PrintUnformatted(j);cJSON_Delete(j);
    if(!raw)return ESP_ERR_NO_MEM;
    httpd_resp_set_type(r,"application/json; charset=utf-8");httpd_resp_set_hdr(r,"Cache-Control","no-store");
    esp_err_t result=httpd_resp_sendstr(r,raw);free(raw);return result;
}
static bool field(cJSON *j,const char *key,char *out,size_t cap) {
    cJSON *v=cJSON_GetObjectItemCaseSensitive(j,key);
    if(!cJSON_IsString(v) || strlen(v->valuestring)>=cap) return false;
    strcpy(out,v->valuestring); return true;
}
static bool parse_secondary_item(cJSON *obj,const online_secondary_t *prev,const online_config_t *primary,
                                 online_target_t slot_target,online_secondary_t *out) {
    if(!cJSON_IsObject(obj))return false;
    memset(out,0,sizeof(*out));
    out->version=1;out->follow_ip=1;out->follow_token=1;
    out->port=(uint16_t)online_target_default_port(slot_target);
    out->enabled=cJSON_IsTrue(cJSON_GetObjectItemCaseSensitive(obj,"enabled"))?1:0;
    if(!out->enabled)return true;
    out->follow_ip=cJSON_IsTrue(cJSON_GetObjectItemCaseSensitive(obj,"followIp"))?1:0;
    out->follow_token=cJSON_IsTrue(cJSON_GetObjectItemCaseSensitive(obj,"followToken"))?1:0;
    cJSON *p=cJSON_GetObjectItemCaseSensitive(obj,"port");
    if(!cJSON_IsNumber(p) || p->valuedouble!=p->valueint || p->valueint<1 || p->valueint>65535)return false;
    out->port=(uint16_t)p->valueint;
    if(!out->follow_ip && !field(obj,"ip",out->ip,sizeof(out->ip)))return false;
    if(!out->follow_token) {
        if(!field(obj,"token",out->token,sizeof(out->token)))return false;
        if(!out->token[0] && prev && prev->token[0])
            memcpy(out->token,prev->token,sizeof(out->token));
    }
    online_config_t resolved={0};online_target_t eff=ONLINE_TARGET_DSH;
    bool ok=online_secondary_valid(out) &&
        online_target_resolve(primary,out,slot_target,&resolved,&eff) &&
        eff==slot_target;
    memset(&resolved,0,sizeof(resolved));
    return ok;
}
static esp_err_t save(httpd_req_t *r) {
    if(!setup_authorized(r))
        return httpd_resp_send_err(r,HTTPD_403_FORBIDDEN,"请重新打开配置页");
    if(saved || r->content_len<=0 || r->content_len>3072) return httpd_resp_send_err(r,HTTPD_400_BAD_REQUEST,"配置无效");
    char *body=malloc((size_t)r->content_len+1);
    if(!body)return httpd_resp_send_err(r,HTTPD_500_INTERNAL_SERVER_ERROR,"内存不足，请重试");
    size_t used=0;
    while(used<(size_t)r->content_len) {
        int n=httpd_req_recv(r,body+used,r->content_len-used);
        if(n<=0){memset(body,0,(size_t)r->content_len+1);free(body);return ESP_FAIL;}
        used+=n;
    }
    body[used]=0;cJSON *j=cJSON_Parse(body);
    memset(body,0,(size_t)r->content_len+1);free(body);
    online_config_t c={.version=1};
    char ip[16]={0};
    cJSON *port=cJSON_GetObjectItemCaseSensitive(j,"port");
    bool keep=cJSON_IsTrue(cJSON_GetObjectItemCaseSensitive(j,"keepWifi"));
    bool wifi_valid;
    if(keep && has_previous) {
        wifi_valid=online_reuse_wifi(&c,&previous);
    } else wifi_valid=!keep && j && field(j,"ssid",c.ssid,sizeof(c.ssid)) && field(j,"password",c.password,sizeof(c.password));
    bool valid=j && wifi_valid &&
        cJSON_IsNumber(port) && port->valuedouble==port->valueint && port->valueint>0 &&
        field(j,"ip",ip,sizeof(ip)) && online_endpoint_from_ip_port(ip,(unsigned)port->valueint,c.url,sizeof(c.url)) &&
        field(j,"token",c.token,sizeof(c.token)) && online_config_valid(&c);

    bool has_targets=false,extra_valid=true;
    online_targets_t *targets=calloc(1,sizeof(*targets));
    if(!targets){cJSON_Delete(j);memset(&c,0,sizeof(c));return httpd_resp_send_err(r,HTTPD_500_INTERNAL_SERVER_ERROR,"内存不足，请重试");}
    online_targets_defaults(targets);
    cJSON *targets_json=j?cJSON_GetObjectItemCaseSensitive(j,"targets"):NULL;
    cJSON *ag_json=j?cJSON_GetObjectItemCaseSensitive(j,"antigravity"):NULL;
    if(valid && targets_json) {
        has_targets=true;
        if(!cJSON_IsObject(targets_json))extra_valid=false;
        else {
            for(unsigned i=0;i<ONLINE_EXTRA_TARGET_COUNT;i++) {
                cJSON *item=cJSON_GetObjectItemCaseSensitive(targets_json,target_keys[i]);
                if(!item)continue;
                if(!parse_secondary_item(item,&previous_targets.items[i],&c,(online_target_t)(i+1),&targets->items[i])) {
                    extra_valid=false;break;
                }
            }
        }
    } else if(valid && ag_json) {
        has_targets=true;
        extra_valid=parse_secondary_item(ag_json,&previous_targets.items[0],&c,ONLINE_TARGET_ANTIGRAVITY,&targets->items[0]);
    }

    bool has_theme_link=false,theme_link=false,has_theme_map=false;
    uint32_t theme_map=0;
    cJSON *tl_json=j?cJSON_GetObjectItemCaseSensitive(j,"themeLink"):NULL;
    if(tl_json) {
        if(!cJSON_IsBool(tl_json))extra_valid=false;
        else {has_theme_link=true;theme_link=cJSON_IsTrue(tl_json);}
    }
    cJSON *map_json=j?cJSON_GetObjectItemCaseSensitive(j,"themeMap"):NULL;
    cJSON *legacy_mask_json=j?cJSON_GetObjectItemCaseSensitive(j,"themeAgMask"):NULL;
    if(map_json) {
        if(!cJSON_IsNumber(map_json) || map_json->valuedouble<0 || map_json->valuedouble>4294967295.0)
            extra_valid=false;
        else {has_theme_map=true;theme_map=online_theme_map_sanitize((uint32_t)map_json->valuedouble);}
    } else if(legacy_mask_json) {
        if(!cJSON_IsNumber(legacy_mask_json) || legacy_mask_json->valuedouble!=legacy_mask_json->valueint ||
           legacy_mask_json->valueint<0 || legacy_mask_json->valueint>65535)extra_valid=false;
        else {has_theme_map=true;theme_map=online_theme_map_from_legacy_mask((uint16_t)legacy_mask_json->valueint);}
    }

    cJSON_Delete(j);
    if(!valid || !extra_valid) {
        memset(&c,0,sizeof(c));memset(targets,0,sizeof(*targets));free(targets);
        return httpd_resp_send_err(r,HTTPD_400_BAD_REQUEST,
            !valid?"检查 Wi-Fi、电脑 IP 和 4 位配对码":"检查多软件 IP、端口和配对码");
    }
    bool stored=online_profile_save(&c,keep);
    if(stored && has_targets)stored=online_targets_save(targets);
    if(stored && has_targets) {
        online_target_t cur_target=online_target_load();
        if(!(online_targets_enabled_mask(targets) & (1u<<(unsigned)cur_target)))
            stored=online_target_save(ONLINE_TARGET_DSH);
    }
    if(stored && has_theme_link)stored=online_theme_link_save(theme_link);
    if(stored && has_theme_map)stored=online_theme_map_save(theme_map);
    memset(&c,0,sizeof(c));memset(targets,0,sizeof(*targets));free(targets);
    if(!stored) return httpd_resp_send_err(r,HTTPD_500_INTERNAL_SERVER_ERROR,"保存失败，原配置保留，请重试");
    saved=true;httpd_resp_set_type(r,"text/plain; charset=utf-8");
    httpd_resp_sendstr(r,"已保存，正在重启连接。手机可退出设备热点。");
    esp_timer_start_once(reboot_timer,1500000);return ESP_OK;
}
esp_err_t online_start_setup(char *description,size_t size) {
    has_previous=online_profile_current(&previous);
    online_targets_load(&previous_targets);
    previous_theme_link=online_theme_link_load();
    previous_theme_map=online_theme_map_load();
    wifi_config_t ap={0};
    snprintf(nonce,sizeof(nonce),"%08lx%08lx%08lx%08lx",(unsigned long)esp_random(),(unsigned long)esp_random(),(unsigned long)esp_random(),(unsigned long)esp_random());
    uint8_t mac[6];esp_err_t mac_result=esp_read_mac(mac,ESP_MAC_WIFI_SOFTAP);
    if(mac_result!=ESP_OK)return mac_result;
    online_hotspot_name(mac,hotspot_ssid);
    memcpy(ap.ap.ssid,hotspot_ssid,strlen(hotspot_ssid));
    ap.ap.ssid_len=strlen((char *)ap.ap.ssid);
    ap.ap.authmode=WIFI_AUTH_OPEN;ap.ap.max_connection=1;ap.ap.channel=1;
    if(!esp_netif_create_default_wifi_sta() || !esp_netif_create_default_wifi_ap()) return ESP_FAIL;
    wifi_init_config_t cfg=WIFI_INIT_CONFIG_DEFAULT();
    esp_err_t e=esp_wifi_init(&cfg); if(e!=ESP_OK)return e;
    if((e=esp_wifi_set_storage(WIFI_STORAGE_RAM))!=ESP_OK || (e=esp_wifi_set_mode(WIFI_MODE_STA))!=ESP_OK ||
       (e=esp_wifi_start())!=ESP_OK)return e;
    /* Blocking scan belongs to this boot worker and happens before AP startup. */
    nearby_count=NETWORK_LIMIT;
    scan_ok=online_setup_scan(nearby,&nearby_count)==ESP_OK;
    ESP_LOGI("bean_setup","pre-hotspot scan: %u networks, success=%d",nearby_count,scan_ok);
    if((e=esp_wifi_stop())!=ESP_OK || (e=esp_wifi_set_mode(WIFI_MODE_APSTA))!=ESP_OK ||
       (e=esp_wifi_set_config(WIFI_IF_AP,&ap))!=ESP_OK || (e=esp_wifi_start())!=ESP_OK)return e;
    esp_timer_create_args_t ta={.callback=reboot,.name="setup_reboot"};
    if((e=esp_timer_create(&ta,&reboot_timer))!=ESP_OK)return e;
    httpd_config_t hc=HTTPD_DEFAULT_CONFIG();hc.stack_size=6144;hc.max_open_sockets=2;hc.max_uri_handlers=12;hc.lru_purge_enable=true;
    httpd_handle_t server=NULL;if((e=httpd_start(&server,&hc))!=ESP_OK)return e;
    httpd_uri_t get={.uri="/",.method=HTTP_GET,.handler=home};
    httpd_uri_t post={.uri="/save",.method=HTTP_POST,.handler=save};
    httpd_uri_t list={.uri="/networks",.method=HTTP_GET,.handler=networks};
    httpd_uri_t refresh={.uri="/scan",.method=HTTP_POST,.handler=rescan};
    httpd_uri_t saved_config={.uri="/current",.method=HTTP_GET,.handler=current};
    if((e=httpd_register_uri_handler(server,&get))!=ESP_OK || (e=httpd_register_uri_handler(server,&post))!=ESP_OK || (e=httpd_register_uri_handler(server,&list))!=ESP_OK || (e=httpd_register_uri_handler(server,&refresh))!=ESP_OK || (e=httpd_register_uri_handler(server,&saved_config))!=ESP_OK)return e;
    const httpd_uri_t appearance_routes[]={
        {.uri="/appearance",.method=HTTP_GET,.handler=appearance},
        {.uri="/background-image.js",.method=HTTP_GET,.handler=background_js},
        {.uri="/background-day.png",.method=HTTP_GET,.handler=day_night_preview},
        {.uri="/background-night.png",.method=HTTP_GET,.handler=day_night_preview},
        {.uri="/background-season.bmp",.method=HTTP_GET,.handler=seasonal_preview},
        {.uri="/background/upload",.method=HTTP_POST,.handler=background_upload},
        {.uri="/background/apply",.method=HTTP_POST,.handler=background_apply},
    };
    for(unsigned i=0;i<sizeof(appearance_routes)/sizeof(appearance_routes[0]);i++)
        if((e=httpd_register_uri_handler(server,&appearance_routes[i]))!=ESP_OK)return e;
    snprintf(description,size,"%s",ap.ap.ssid);
    return ESP_OK;
}
