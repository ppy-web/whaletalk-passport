#include "online_state.h"
#include <string.h>
#include <stdio.h>
#include <errno.h>
static bool bounded(const char *s,size_t n) { return memchr(s,0,n)!=NULL; }
static bool valid_token_string(const char *token,bool *is_pairing) {
    if(!token || !*token)return false;
    size_t len=strlen(token);
    bool pairing=len==4 && strspn(token,"0123456789")==4;
    if(is_pairing)*is_pairing=pairing;
    if(!pairing && len<24)return false;
    if(strpbrk(token,"\r\n\t "))return false;
    for(size_t i=0;i<len;i++) {
        unsigned char ch=(unsigned char)token[i];
        if(ch<0x20 || ch==0x7f)return false;
    }
    return true;
}
static bool is_private_ipv4_url(const char *url) {
    unsigned a=0,b=0,d=0,e=0,port=0;int used=0;
    if(!url)return false;
    if(sscanf(url,"ws://%u.%u.%u.%u:%u/api/realtime%n",&a,&b,&d,&e,&port,&used)!=5 ||
       (size_t)used!=strlen(url) || a>255 || b>255 || d>255 || e>255 || !port || port>65535)
        return false;
    return a==10 || (a==172 && b>=16 && b<=31) || (a==192 && b==168);
}
bool online_token_valid(const char *token,bool require_private_ip,const char *ip) {
    bool pairing=false;
    if(!valid_token_string(token,&pairing))return false;
    if(pairing && require_private_ip) {
        char url[64];
        if(!online_endpoint_from_ip_port(ip,3101,url,sizeof(url)))return false;
        if(!is_private_ipv4_url(url))return false;
    }
    return true;
}
bool online_config_valid(const online_config_t *c) {
    if(!c || c->version!=1 || !bounded(c->ssid,sizeof(c->ssid)) ||
       !bounded(c->password,sizeof(c->password)) || !bounded(c->url,sizeof(c->url)) ||
       !bounded(c->token,sizeof(c->token)) || !c->ssid[0]) return false;
    size_t pass=strlen(c->password);
    if(pass && (pass<8 || pass>63)) return false;
    const char *host=NULL;
    if(!strncmp(c->url,"ws://",5)) host=c->url+5;
    if(!strncmp(c->url,"wss://",6)) host=c->url+6;
    bool pairing=false;
    if(!host || !*host || *host=='/' || !valid_token_string(c->token,&pairing)) return false;
    if(strpbrk(c->url,"@?#\r\n\t ")) return false;
    const char *path=strchr(host,'/');
    if(!path || strcmp(path,"/api/realtime")) return false;
    if(pairing && !is_private_ipv4_url(c->url)) return false;
    return true;
}
bool online_url_extract_host_port(const char *url,char *host,size_t host_size,unsigned *port) {
    if(!url || !host || !host_size || !port)return false;
    const char *p=NULL;
    bool tls=false;
    if(!strncmp(url,"ws://",5))p=url+5;
    else if(!strncmp(url,"wss://",6)){p=url+6;tls=true;}
    if(!p || !*p || *p=='/' || *p=='[')return false;
    const char *slash=strchr(p,'/');
    size_t authority_len=slash?(size_t)(slash-p):strlen(p);
    if(!authority_len)return false;
    const char *colon=memchr(p,':',authority_len);
    size_t host_len=colon?(size_t)(colon-p):authority_len;
    if(!host_len || host_len>=host_size)return false;
    memcpy(host,p,host_len);host[host_len]='\0';
    unsigned parsed=tls?443u:3101u;
    if(colon) {
        size_t port_len=authority_len-host_len-1;
        if(!port_len || port_len>5)return false;
        parsed=0;
        for(size_t i=0;i<port_len;i++) {
            char ch=colon[1+i];
            if(ch<'0' || ch>'9')return false;
            parsed=parsed*10+(unsigned)(ch-'0');
        }
        if(!parsed || parsed>65535)return false;
    }
    *port=parsed;
    return true;
}
bool online_secondary_valid(const online_secondary_t *s) {
    if(!s || s->version!=1 || s->enabled>1 || s->follow_ip>1 || s->follow_token>1 || s->reserved!=0)return false;
    if(!bounded(s->ip,sizeof(s->ip)) || !bounded(s->token,sizeof(s->token)))return false;
    if(!s->enabled)return true;
    if(!s->port)return false;
    if(!s->follow_ip) {
        char url[64];
        if(!online_endpoint_from_ip_port(s->ip,s->port,url,sizeof(url)))return false;
    }
    if(!s->follow_token) {
        if(!online_token_valid(s->token,!s->follow_ip,s->ip))return false;
    }
    return true;
}
static bool resolve_secondary_slot(const online_config_t *primary,const online_secondary_t *secondary,
                                   online_target_t slot_target,online_config_t *resolved,online_target_t *effective) {
    if(!primary || !resolved || !effective)return false;
    if(slot_target>ONLINE_TARGET_DSH && slot_target<ONLINE_TARGET_COUNT &&
       secondary && secondary->enabled && online_secondary_valid(secondary)) {
        char host[64]={0};unsigned primary_port=0;
        const char *target_ip=secondary->ip;
        if(secondary->follow_ip) {
            if(!online_url_extract_host_port(primary->url,host,sizeof(host),&primary_port))goto fallback;
            target_ip=host;
        }
        online_config_t candidate={.version=1};
        memcpy(candidate.ssid,primary->ssid,sizeof(candidate.ssid));
        memcpy(candidate.password,primary->password,sizeof(candidate.password));
        if(!online_endpoint_from_ip_port(target_ip,secondary->port,candidate.url,sizeof(candidate.url)))goto fallback;
        const char *tok=secondary->follow_token?primary->token:secondary->token;
        if(strlen(tok)>=sizeof(candidate.token))goto fallback;
        memcpy(candidate.token,tok,strlen(tok)+1);
        if(online_config_valid(&candidate)) {
            *resolved=candidate;
            memset(&candidate,0,sizeof(candidate));
            *effective=slot_target;
            return true;
        }
        memset(&candidate,0,sizeof(candidate));
    }
fallback:
    *resolved=*primary;
    *effective=ONLINE_TARGET_DSH;
    return online_config_valid(resolved);
}
bool online_target_resolve(const online_config_t *primary,const online_secondary_t *secondary,
                           online_target_t requested,online_config_t *resolved,online_target_t *effective) {
    online_target_t slot=online_target_normalize((unsigned)requested);
    return resolve_secondary_slot(primary,secondary,slot,resolved,effective);
}
void online_targets_defaults(online_targets_t *out) {
    if(!out)return;
    memset(out,0,sizeof(*out));
    out->version=1;
    for(unsigned i=0;i<ONLINE_EXTRA_TARGET_COUNT;i++) {
        out->items[i].version=1;
        out->items[i].follow_ip=1;
        out->items[i].follow_token=1;
        out->items[i].port=(uint16_t)online_target_default_port((online_target_t)(i+1));
    }
}
bool online_targets_valid(const online_targets_t *targets) {
    if(!targets || targets->version!=1)return false;
    for(unsigned i=0;i<ONLINE_EXTRA_TARGET_COUNT;i++) {
        if(!online_secondary_valid(&targets->items[i]))return false;
    }
    return true;
}
uint8_t online_targets_enabled_mask(const online_targets_t *targets) {
    uint8_t mask=1u<<ONLINE_TARGET_DSH;
    if(!targets || targets->version!=1)return mask;
    for(unsigned i=0;i<ONLINE_EXTRA_TARGET_COUNT;i++) {
        if(targets->items[i].enabled && online_secondary_valid(&targets->items[i]))
            mask|=(uint8_t)(1u<<(i+1));
    }
    return mask;
}
bool online_targets_resolve(const online_config_t *primary,const online_targets_t *targets,
                            online_target_t requested,online_config_t *resolved,online_target_t *effective) {
    online_target_t norm=online_target_normalize((unsigned)requested);
    const online_secondary_t *slot=(norm>ONLINE_TARGET_DSH && targets && targets->version==1)
        ?&targets->items[norm-1]:NULL;
    return resolve_secondary_slot(primary,slot,norm,resolved,effective);
}
bool online_reuse_wifi(online_config_t *next,const online_config_t *previous) {
    if(!next || !online_config_valid(previous))return false;
    memcpy(next->ssid,previous->ssid,sizeof(next->ssid));
    memcpy(next->password,previous->password,sizeof(next->password));
    return true;
}
bool online_fragment(size_t *used,size_t cap,size_t off,size_t len,size_t total) {
    if(!off) *used=0;
    if(total>=cap || off!=*used || off>total || len>total-off) { *used=0;return false; }
    *used+=len; return true;
}
void online_ptt_arm_state(online_ptt_control_t *p) {
    unsigned sequence=atomic_fetch_add(&p->sequence,1)+1;
    if(!sequence)atomic_fetch_add(&p->sequence,1);
    atomic_store(&p->ack,0);atomic_store(&p->audio_started,false);atomic_store(&p->capture_stopped,false);
    atomic_store(&p->mode,PTT_ARMED);
}
void online_ptt_start_state(online_ptt_control_t *p,bool ready) {
    unsigned expected=PTT_ARMED;
    if(!atomic_compare_exchange_strong(&p->mode,&expected,PTT_ACTIVE) && expected!=PTT_FAILED)
        atomic_store(&p->problem,ready && !atomic_load(&p->supported)?1:2);
}
void online_ptt_release_state(online_ptt_control_t *p) {
    unsigned expected=PTT_ARMED;
    if(atomic_compare_exchange_strong(&p->mode,&expected,PTT_IDLE))return;
    expected=PTT_ACTIVE;
    if(atomic_compare_exchange_strong(&p->mode,&expected,PTT_DRAINING))return;
    if(expected==PTT_FAILED)atomic_store(&p->mode,PTT_IDLE);
}
bool online_ptt_release_waiting(online_ptt_control_t *p,bool wait_cue) {
    if(!wait_cue || atomic_load(&p->audio_started))return false;
    unsigned expected=PTT_ACTIVE;
    return atomic_compare_exchange_strong(&p->mode,&expected,PTT_IDLE);
}
void online_ptt_fail_state(online_ptt_control_t *p,unsigned problem) {
    atomic_store(&p->problem,problem);atomic_store(&p->mode,PTT_FAILED);
}
bool online_ptt_frame_valid(const online_ptt_control_t *p,unsigned sequence,bool sending) {
    unsigned mode=atomic_load(&p->mode);
    return sequence==atomic_load(&p->sequence) && (mode==PTT_ACTIVE || mode==PTT_DRAINING || (!sending && mode==PTT_ARMED));
}
bool online_ptt_commit_ready(const online_ptt_control_t *p,unsigned sequence,bool empty) {
    return empty && atomic_load(&p->mode)==PTT_DRAINING && sequence==atomic_load(&p->sequence) &&
        atomic_load(&p->ack)==sequence && atomic_load(&p->capture_stopped);
}
const char *online_phase_text(online_phase_t p) {
    static const char *const names[]={"配置后端","正在连接","准备好了","你说，我在听","思考一下","正在回答","连接失败"};
    return p<=ONLINE_ERROR?names[p]:names[ONLINE_ERROR];
}

bool online_session_compatible(const char *version, bool input_audio, bool receipts) {
    return version && !strcmp(version,"7.0.0") && input_audio && receipts;
}

const char *online_error_text(const char *code) {
    if(!code)return "后端错误，请检查服务配置";
    if(!strcmp(code,"passport-asr-unavailable"))return "请先准备 DSH 语音识别";
    if(!strcmp(code,"passport-recognition-failed"))return "语音识别失败";
    if(!strcmp(code,"passport-speech-failed"))return "请检查 DSH 语音合成";
    if(!strcmp(code,"passport-request-timeout"))return "等待超时";
    if(!strcmp(code,"passport-session-unavailable") || !strcmp(code,"passport-preset-unavailable"))return "请检查 DSH 对话配置";
    if(!strcmp(code,"passport-preset-changed"))return "请在 DSH 刷新预设";
    if(!strcmp(code,"passport-speech-too-short"))return "说话太短";
    if(!strcmp(code,"passport-no-speech"))return "没有听清";
    if(!strcmp(code,"passport-no-reply"))return "没有语音回复";
    if(!strcmp(code,"passport-turn-failed"))return "对话失败";
    if(!strcmp(code,"passport-reply-too-long"))return "回复太长";
    if(!strcmp(code,"passport-playback-failed"))return "播音中断";
    if(!strcmp(code,"passport-asr-key-required"))return "请在 DSH 配置识别密钥";
    if(!strcmp(code,"passport-asr-auth-failed"))return "识别密钥无效，请检查 DSH";
    if(!strcmp(code,"passport-asr-permission-denied"))return "请先开通所选语音识别服务";
    if(!strcmp(code,"passport-asr-quota-exceeded"))return "识别额度不足，请检查账户";
    if(!strcmp(code,"passport-asr-rate-limited"))return "识别请求过多";
    if(!strcmp(code,"passport-asr-timeout"))return "识别超时";
    if(!strcmp(code,"passport-asr-network-failed"))return "识别网络异常";
    if(!strcmp(code,"passport-recording-too-long"))return "录音太长";
    return "后端错误，请检查服务配置";
}

bool online_error_recoverable(const char *code) {
    static const char *const codes[]={"passport-recognition-failed","passport-speech-failed","passport-request-timeout",
        "passport-no-speech","passport-no-reply","passport-turn-failed","passport-reply-too-long",
        "passport-playback-failed","passport-speech-too-short","passport-recording-too-long"};
    if(!code)return false;
    if(!strncmp(code,"passport-asr-",13) && strcmp(code,"passport-asr-unavailable"))return true;
    for(unsigned i=0;i<sizeof(codes)/sizeof(codes[0]);i++)if(!strcmp(code,codes[i]))return true;
    return false;
}
bool online_feedback_progress(online_feedback_t *f,const char *turn,const char *phase,uint64_t now) {
    if(!turn || !*turn || strlen(turn)>=sizeof(f->turn))return false;
    const char *label=NULL;
    if(!strcmp(phase,"capturing"))label="正在收音";
    if(!strcmp(phase,"recognizing"))label="正在识别";
    if(!strcmp(phase,"thinking"))label="正在思考";
    if(!strcmp(phase,"tool"))label="正在执行工具";
    if(!strcmp(phase,"synthesizing"))label="正在合成语音";
    if(!strcmp(phase,"playing"))label="正在回答";
    if(!label)return false;
    if(!strcmp(f->turn,turn) && f->settled)return false;
    if(f->turn[0] && !f->settled && strcmp(f->turn,turn))return false;
    bool waiting=strcmp(phase,"capturing") && strcmp(phase,"playing");
    if(strcmp(f->turn,turn) || (waiting && !f->waiting))f->since=now;
    snprintf(f->turn,sizeof(f->turn),"%s",turn);f->phase=label;f->problem=NULL;f->settled=false;
    f->waiting=waiting;
    return true;
}
bool online_feedback_result(online_feedback_t *f,const char *turn,const char *result,const char *code) {
    if(!turn || !*turn || strlen(turn)>=sizeof(f->turn))return false;
    if(!strcmp(f->turn,turn) && f->settled)return false;
    if(f->turn[0] && !f->settled && strcmp(f->turn,turn))return false;
    if(strcmp(result,"failed") && strcmp(result,"completed") && strcmp(result,"cancelled"))return false;
    snprintf(f->turn,sizeof(f->turn),"%s",turn);f->phase=NULL;f->settled=true;
    f->problem=!strcmp(result,"failed")?online_error_text(code):NULL;
    return true;
}
void online_feedback_text(const online_feedback_t *f,uint64_t now,char *out,size_t size) {
    const char *text=f->problem?f->problem:"";
    if(!f->problem && f->phase && f->waiting && now>=f->since && now-f->since>=8000 && now-f->since<11000)
        text="耗时较长，按下键取消";
    snprintf(out,size,"%s",text);
}

const char *online_connection_error(int http_status,int socket_error,bool has_ip) {
    if(!has_ip)return "Wi-Fi 断开，正在重连";
    if(http_status==401 || http_status==403)return "配对码不一致\n请核对电脑与设备";
    if(http_status==404)return "连接端口错误\n请核对电脑端口";
    if(http_status==503)return "连接暂不可用\n请稍后重试";
    if(socket_error==ECONNREFUSED)return "电脑未开启连接\n请在 DSH 开启连接器";
    if(socket_error==ETIMEDOUT)return "连接电脑超时\n请检查 IP 与防火墙";
    return "无法连接电脑\n请核对 IP 与连接器";
}

bool online_endpoint_from_ip(const char *ip,char *out,size_t size) {
    return online_endpoint_from_ip_port(ip,3101,out,size);
}
bool online_endpoint_from_ip_port(const char *ip,unsigned port,char *out,size_t size) {
    if(!ip || !*ip || strlen(ip)>15 || !out || !size || !port || port>65535)return false;
    unsigned parts=0,value=0,digits=0,octets[4]={0};
    for(const char *p=ip;;p++) {
        if(*p>='0' && *p<='9') {
            if(digits==1 && value==0)return false;
            if(++digits>3)return false;
            value=value*10+(unsigned)(*p-'0');if(value>255)return false;
        } else if(*p=='.' || !*p) {
            if(!digits || ++parts>4)return false;
            octets[parts-1]=value;
            if(!*p)break;
            value=digits=0;
        } else return false;
    }
    if(parts!=4)return false;
    if(octets[0]==0 || octets[0]==127 || octets[0]>=224)return false;
    bool lan=octets[0]==10 || (octets[0]==172 && octets[1]>=16 && octets[1]<=31) ||
        (octets[0]==192 && octets[1]==168);
    int n=snprintf(out,size,"%s://%s:%u/api/realtime",lan?"ws":"wss",ip,port);
    return n>0 && (size_t)n<size;
}

online_theme_t online_theme_normalize(unsigned stored) {
    return stored==ONLINE_THEME_WHALE_MAID || stored==ONLINE_THEME_CLAUDE ||
        stored==ONLINE_THEME_BACKGROUND_ONLY || stored==ONLINE_THEME_CHATGPT || stored==ONLINE_THEME_HAKIMI
        ?(online_theme_t)stored:ONLINE_THEME_WHALE;
}
online_target_t online_target_normalize(unsigned stored) {
    return stored<ONLINE_TARGET_COUNT?(online_target_t)stored:ONLINE_TARGET_DSH;
}
online_target_t online_target_toggle(online_target_t current) {
    return online_target_normalize((unsigned)current)==ONLINE_TARGET_ANTIGRAVITY?ONLINE_TARGET_DSH:ONLINE_TARGET_ANTIGRAVITY;
}
online_target_t online_target_next_enabled(online_target_t current,uint8_t enabled_mask) {
    online_target_t cur=online_target_normalize((unsigned)current);
    uint8_t mask=(uint8_t)(enabled_mask | (1u<<ONLINE_TARGET_DSH));
    for(unsigned step=1;step<ONLINE_TARGET_COUNT;step++) {
        online_target_t cand=(online_target_t)(((unsigned)cur+step)%ONLINE_TARGET_COUNT);
        if(mask & (1u<<(unsigned)cand))return cand;
    }
    return ONLINE_TARGET_DSH;
}
unsigned online_target_default_port(online_target_t target) {
    static const unsigned ports[ONLINE_TARGET_COUNT]={3101,3102,3103,3104};
    return ports[online_target_normalize((unsigned)target)];
}
const char *online_target_name(online_target_t target) {
    static const char *const names[ONLINE_TARGET_COUNT]={"DSH","Antigravity","Claude","Codex"};
    return names[online_target_normalize((unsigned)target)];
}
const char *online_target_short_name(online_target_t target) {
    static const char *const names[ONLINE_TARGET_COUNT]={"DSH","AG","Claude","Codex"};
    return names[online_target_normalize((unsigned)target)];
}
uint16_t online_theme_mask_sanitize(uint16_t mask) {
    uint16_t allowed=0;
    for(unsigned i=0;i<ONLINE_THEME_COUNT && i<16;i++) {
        if(online_theme_normalize(i)==(online_theme_t)i)allowed|=(uint16_t)(1u<<i);
    }
    return (uint16_t)(mask & allowed);
}
online_target_t online_theme_target(online_theme_t theme,uint16_t ag_mask) {
    online_theme_t normalized=online_theme_normalize((unsigned)theme);
    return ((unsigned)normalized<16 && (ag_mask & (1u<<(unsigned)normalized)))
        ?ONLINE_TARGET_ANTIGRAVITY:ONLINE_TARGET_DSH;
}
uint32_t online_theme_map_sanitize(uint32_t map) {
    uint32_t clean=0;
    for(unsigned i=0;i<ONLINE_THEME_COUNT && i<16;i++) {
        if(online_theme_normalize(i)!=(online_theme_t)i)continue;
        unsigned val=(map>>(i*2u))&0x3u;
        if(val<ONLINE_TARGET_COUNT)clean|=(val<<(i*2u));
    }
    return clean;
}
online_target_t online_theme_map_get(uint32_t map,online_theme_t theme) {
    unsigned id=(unsigned)online_theme_normalize((unsigned)theme);
    if(id>=16)return ONLINE_TARGET_DSH;
    return online_target_normalize((map>>(id*2u))&0x3u);
}
uint32_t online_theme_map_set(uint32_t map,online_theme_t theme,online_target_t target) {
    unsigned id=(unsigned)online_theme_normalize((unsigned)theme);
    if(id>=16)return online_theme_map_sanitize(map);
    uint32_t cleared=map & ~(0x3u<<(id*2u));
    uint32_t val=(uint32_t)online_target_normalize((unsigned)target);
    return online_theme_map_sanitize(cleared | (val<<(id*2u)));
}
uint32_t online_theme_map_from_legacy_mask(uint16_t ag_mask) {
    uint32_t clean=0;
    uint16_t sanitized=online_theme_mask_sanitize(ag_mask);
    for(unsigned i=0;i<ONLINE_THEME_COUNT && i<16;i++) {
        if(sanitized & (1u<<i))clean|=((uint32_t)ONLINE_TARGET_ANTIGRAVITY<<(i*2u));
    }
    return clean;
}
bool online_theme_map_find_theme(uint32_t map,online_target_t target,
                                 online_theme_t current,online_theme_t *out) {
    static const online_theme_t order[]={
        ONLINE_THEME_WHALE,ONLINE_THEME_WHALE_MAID,ONLINE_THEME_CLAUDE,
        ONLINE_THEME_CHATGPT,ONLINE_THEME_HAKIMI,ONLINE_THEME_BACKGROUND_ONLY
    };
    online_target_t goal=online_target_normalize((unsigned)target);
    online_theme_t cur=online_theme_normalize((unsigned)current);
    if(online_theme_map_get(map,cur)==goal) {
        if(out)*out=cur;
        return true;
    }
    for(unsigned i=0;i<sizeof(order)/sizeof(order[0]);i++) {
        if(online_theme_map_get(map,order[i])==goal) {
            if(out)*out=order[i];
            return true;
        }
    }
    return false;
}
online_background_t online_background_normalize(unsigned stored) {
    return stored<ONLINE_BACKGROUND_COUNT?(online_background_t)stored:ONLINE_BACKGROUND_DAY;
}
online_background_t online_background_next(online_background_t current,bool has_custom) {
    static const online_background_t next[ONLINE_BACKGROUND_COUNT]={
        [ONLINE_BACKGROUND_DAY]=ONLINE_BACKGROUND_NIGHT,
        [ONLINE_BACKGROUND_NIGHT]=ONLINE_BACKGROUND_SPRING,
        [ONLINE_BACKGROUND_SPRING]=ONLINE_BACKGROUND_SUMMER,
        [ONLINE_BACKGROUND_SUMMER]=ONLINE_BACKGROUND_AUTUMN,
        [ONLINE_BACKGROUND_AUTUMN]=ONLINE_BACKGROUND_WINTER,
        [ONLINE_BACKGROUND_WINTER]=ONLINE_BACKGROUND_CUSTOM,
        [ONLINE_BACKGROUND_CUSTOM]=ONLINE_BACKGROUND_OFF,
        [ONLINE_BACKGROUND_OFF]=ONLINE_BACKGROUND_DAY,
    };
    online_background_t choice=next[online_background_normalize(current)];
    return choice==ONLINE_BACKGROUND_CUSTOM && !has_custom?ONLINE_BACKGROUND_OFF:choice;
}
static const unsigned volume_steps[]={0,25,50,75,90,100};
unsigned online_volume_next(unsigned current) {
    for(unsigned i=0;i<sizeof(volume_steps)/sizeof(volume_steps[0]);i++)
        if(volume_steps[i]>current)return volume_steps[i];
    return 0;
}
unsigned online_volume_normalize(unsigned stored) {
    for(unsigned i=0;i<sizeof(volume_steps)/sizeof(volume_steps[0]);i++)
        if(volume_steps[i]==stored)return stored;
    return ONLINE_VOLUME_DEFAULT;
}
unsigned online_brightness_normalize(unsigned stored) {
    return stored==25 || stored==50 || stored==75 || stored==100?stored:100;
}
unsigned online_brightness_next(unsigned current) {
    return online_brightness_normalize(current)%100+25;
}
online_idle_t online_idle_normalize(unsigned stored) {
    return stored<=ONLINE_IDLE_NEVER?(online_idle_t)stored:ONLINE_IDLE_1_MIN;
}
online_idle_t online_idle_next(online_idle_t current) {
    return (online_idle_t)((online_idle_normalize(current)+1)%4);
}
uint64_t online_idle_timeout_ms(online_idle_t setting) {
    static const uint64_t values[]={60000,180000,600000,0};
    return values[online_idle_normalize(setting)];
}
bool online_screen_step(online_screen_t *screen,uint64_t now_ms,bool activity,bool keep_awake,uint64_t timeout_ms) {
    if(!screen->initialized || activity || keep_awake || !timeout_ms) {
        screen->initialized=true;screen->activity_ms=now_ms;screen->asleep=false;
    } else if(now_ms-screen->activity_ms>=timeout_ms)screen->asleep=true;
    return screen->asleep;
}
bool online_standby_busy(online_phase_t phase,unsigned mode,bool reply_pending,
                         bool host_busy,bool capturing,bool feedback_pending) {
    return phase==ONLINE_SETUP || phase==ONLINE_THINKING || phase==ONLINE_SPEAKING ||
        mode==PTT_ARMED || mode==PTT_ACTIVE || mode==PTT_DRAINING ||
        reply_pending || host_busy || capturing || feedback_pending;
}
online_theme_t online_theme_next(online_theme_t theme) {
    switch(online_theme_normalize(theme)) {
        case ONLINE_THEME_WHALE: return ONLINE_THEME_WHALE_MAID;
        case ONLINE_THEME_WHALE_MAID: return ONLINE_THEME_CLAUDE;
        case ONLINE_THEME_CLAUDE: return ONLINE_THEME_CHATGPT;
        case ONLINE_THEME_CHATGPT: return ONLINE_THEME_HAKIMI;
        case ONLINE_THEME_HAKIMI: return ONLINE_THEME_BACKGROUND_ONLY;
        default: return ONLINE_THEME_WHALE;
    }
}
online_avatar_t online_avatar_frame(online_theme_t theme,online_phase_t phase,bool mic,unsigned level,uint64_t now_ms) {
    if(phase==ONLINE_ERROR)return ONLINE_AVATAR_ERROR;
    if(phase==ONLINE_THINKING) {
        if(theme==ONLINE_THEME_WHALE)return ONLINE_AVATAR_THINKING;
        /* Bounded 3.2 s loop, at most ~3 frame changes/s. No dependency on
         * server traffic, no return to listening or fabricated completion. */
        unsigned tick=now_ms%3200;
        if(tick>=2200 && tick<2360)return ONLINE_AVATAR_BLINK;
        return tick>=1400 && tick<1800?ONLINE_AVATAR_LISTENING:ONLINE_AVATAR_THINKING;
    }
    if(phase==ONLINE_SPEAKING) {
        bool alternate=(now_ms/160)%2;
        if(theme==ONLINE_THEME_WHALE) {
            unsigned tick=now_ms%3500;
            bool mouth_open=level>1800 && !alternate;
            if(tick>=1200 && tick<1350)
                return mouth_open?ONLINE_AVATAR_SPEAKING_BLINK:ONLINE_AVATAR_SPEAKING_CLOSED_BLINK;
            return mouth_open?ONLINE_AVATAR_SPEAKING:ONLINE_AVATAR_SPEAKING_CLOSED;
        }
        return level>1800 && alternate?ONLINE_AVATAR_SPEAKING:ONLINE_AVATAR_IDLE;
    }
    if(mic && (phase==ONLINE_LISTENING || phase==ONLINE_READY))return ONLINE_AVATAR_LISTENING;
    if(theme==ONLINE_THEME_WHALE) {
        if(phase==ONLINE_READY || phase==ONLINE_LISTENING) {
            unsigned tick=now_ms%4600;
            if(tick>=2650 && tick<3100)return ONLINE_AVATAR_EATING;
            if(tick>=3100 && tick<3800)return ONLINE_AVATAR_BLINK;
        }
        return ONLINE_AVATAR_IDLE;
    }
    return now_ms%4500<120?ONLINE_AVATAR_BLINK:ONLINE_AVATAR_IDLE;
}

unsigned online_menu_items(const online_menu_t *menu) {
    switch(menu->page) {
        case ONLINE_SETTINGS: return ONLINE_MENU_COUNT;
        case ONLINE_DISPLAY: return ONLINE_DISPLAY_COUNT;
        case ONLINE_SOUND: return ONLINE_SOUND_COUNT;
        case ONLINE_CONNECTION: return menu->network_count+3;
        default: return 0;
    }
}

static online_action_t resume_network(const online_menu_t *menu) {
    return menu->provisioning && menu->network_count?ONLINE_ACTION_RESUME:ONLINE_ACTION_NONE;
}
static online_action_t return_home(online_menu_t *menu) {
    menu->page=ONLINE_HOME;
    menu->selected=0;
    return resume_network(menu);
}

online_action_t online_menu_key(online_menu_t *m,online_key_t key) {
    if(key==ONLINE_KEY_UP_LONG || key==ONLINE_KEY_DOWN_LONG) {
        if(m->page==ONLINE_SETTINGS) {
            unsigned offset=key==ONLINE_KEY_DOWN_LONG?ONLINE_MENU_COLUMNS:ONLINE_MENU_COUNT-ONLINE_MENU_COLUMNS;
            m->selected=(m->selected+offset)%ONLINE_MENU_COUNT;
            return ONLINE_ACTION_NONE;
        }
        if(key==ONLINE_KEY_DOWN_LONG && m->page==ONLINE_CONNECTION &&
           m->selected>=1 && m->selected<=m->network_count)
            return ONLINE_ACTION_NETWORK_DELETE;
        return key==ONLINE_KEY_UP_LONG?ONLINE_ACTION_OVERLAY:ONLINE_ACTION_NONE;
    }
    if(key==ONLINE_KEY_LONG) {
        if(m->page!=ONLINE_HOME)return return_home(m);
        m->page=ONLINE_SETTINGS;m->selected=0;
        return ONLINE_ACTION_NONE;
    }
    if(m->page==ONLINE_HOME) {
        if(key==ONLINE_KEY_OK)return m->provisioning?resume_network(m):ONLINE_ACTION_MIC;
        if(key==ONLINE_KEY_OK_DOUBLE)return m->provisioning?ONLINE_ACTION_NONE:ONLINE_ACTION_TARGET;
        if(key==ONLINE_KEY_UP)return ONLINE_ACTION_VOLUME;
        if(key==ONLINE_KEY_DOWN)return ONLINE_ACTION_CANCEL;
        return ONLINE_ACTION_NONE;
    }
    unsigned count=online_menu_items(m);
    if(count && (key==ONLINE_KEY_UP || key==ONLINE_KEY_DOWN)) {
        m->selected=(m->selected+(key==ONLINE_KEY_DOWN?1:count-1))%count;
        return ONLINE_ACTION_NONE;
    }
    if(key!=ONLINE_KEY_OK)return ONLINE_ACTION_NONE;
    switch(m->page) {
        case ONLINE_SETTINGS: {
            static const online_page_t pages[]={
                [ONLINE_MENU_DISPLAY]=ONLINE_DISPLAY,[ONLINE_MENU_STATUS]=ONLINE_STATUS,
                [ONLINE_MENU_SOUND]=ONLINE_SOUND,[ONLINE_MENU_UPLOAD]=ONLINE_HOME,
                [ONLINE_MENU_HOME]=ONLINE_HOME,[ONLINE_MENU_CONNECTION]=ONLINE_CONNECTION,
            };
            if(m->selected>=ONLINE_MENU_COUNT)break;
            if(m->selected==ONLINE_MENU_HOME)return return_home(m);
            bool setup=m->selected==ONLINE_MENU_UPLOAD;
            m->page=pages[m->selected];
            m->selected=0;
            return setup?ONLINE_ACTION_SETUP:ONLINE_ACTION_NONE;
        }
        case ONLINE_DISPLAY:
            if(m->selected==ONLINE_DISPLAY_THEME)return ONLINE_ACTION_THEME;
            if(m->selected==ONLINE_DISPLAY_THEME_LINK)return ONLINE_ACTION_THEME_LINK;
            if(m->selected==ONLINE_DISPLAY_BACKGROUND)return ONLINE_ACTION_BACKGROUND;
            if(m->selected==ONLINE_DISPLAY_BRIGHTNESS)return ONLINE_ACTION_BRIGHTNESS;
            if(m->selected==ONLINE_DISPLAY_IDLE)return ONLINE_ACTION_IDLE;
            if(m->selected==ONLINE_DISPLAY_OVERLAY)return ONLINE_ACTION_OVERLAY;
            m->page=ONLINE_SETTINGS;m->selected=ONLINE_MENU_DISPLAY;
            break;
        case ONLINE_STATUS:
            m->page=ONLINE_SETTINGS;m->selected=ONLINE_MENU_STATUS;
            break;
        case ONLINE_SOUND:
            if(m->selected==ONLINE_SOUND_VOLUME)return ONLINE_ACTION_VOLUME;
            if(m->selected==ONLINE_SOUND_CUE)return ONLINE_ACTION_CUE;
            m->page=ONLINE_SETTINGS;m->selected=ONLINE_MENU_SOUND;
            break;
        case ONLINE_CONNECTION:
            if(m->selected==0)return ONLINE_ACTION_TARGET;
            if(m->selected<=m->network_count)return m->selected>1?ONLINE_ACTION_NETWORK:resume_network(m);
            if(m->selected==m->network_count+1) {
                m->page=ONLINE_HOME;m->selected=0;
                return ONLINE_ACTION_SETUP;
            }
            m->page=ONLINE_SETTINGS;m->selected=ONLINE_MENU_CONNECTION;
            break;
        default: break;
    }
    return ONLINE_ACTION_NONE;
}

bool online_playback_prefill_wait(unsigned queued,unsigned elapsed_ms) {
    return queued>0 && queued<24 && elapsed_ms<350;
}

online_time_action_t online_time_step(online_time_wait_t *w, bool has_ip,
                                     bool needs_time, uint64_t now_ms) {
    if (!has_ip || !needs_time) { memset(w,0,sizeof(*w)); return ONLINE_TIME_IDLE; }
    if (!w->active) {
        w->active=true; w->started_ms=w->retry_ms=now_ms;
        return ONLINE_TIME_START;
    }
    w->timed_out=now_ms-w->started_ms>=10000;
    if (now_ms-w->retry_ms>=10000) {
        w->retry_ms=now_ms;
        w->source_index=(w->source_index+1)%3;
        return ONLINE_TIME_RETRY;
    }
    return ONLINE_TIME_WAIT;
}
