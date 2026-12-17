/* ascent_picker_osd.c — see ascent_picker_osd.h. Pure text render, no I/O. */
#include "ascent_picker_osd.h"

static void puts_(char *o, int cap, int *pos, const char *s)
{ while (*s && *pos < cap - 1) o[(*pos)++] = *s++; }

/* A link sample never promotes a requested target to a verified switch. */
void a_posd_observe(a_pctl *c, const au8 *peer, au64 now)
{
    int slot = -1;
    if (peer && !c->busy && !c->faulted && !c->quiesced && c->enabled &&
        a_sw_target_valid(peer) && !(peer[0]==0x66 && !peer[1] && !peer[2] && !peer[3])) {
        for (int i=0; i<c->n_cfg; i++) {
            if (!c->cells[i].valid || a_memcmp(peer,c->cells[i].bbid,4)) continue;
            if (slot>=0) {slot=-1; break;}
            slot=i;
        }
    }
    if (slot<0 || slot!=c->observed_slot || now<=c->observed_at || now-c->observed_at>500)
        c->linked_samples=0;
    c->observed_at=now;
    c->observed_slot=slot;
    if (slot>=0 && c->linked_samples<3) c->linked_samples++;
    c->linked_slot=c->linked_samples==3 ? slot : -1;
}

int a_posd_format(const a_pctl *c, const a_pcfg *cfg, char *out, int cap)
{
    int pos = 0;
    if (cap <= 0) return 0;
    if (!c->enabled || c->quiesced || (cfg && cfg->display_hidden)) {            /* hidden: never a <2-aircraft bar */
        puts_(out, cap, &pos, "show 0\n");
        out[pos < cap ? pos : cap - 1] = 0;
        return pos;
    }
    puts_(out, cap, &pos, "show 1\n");
    puts_(out,cap,&pos,(cfg && cfg->theme) ? "theme 1\n" : "theme 0\n");
    puts_(out,cap,&pos,"iconscale ");
    au32 scale=(cfg && cfg->iconscale) ? cfg->iconscale : 100;
    char digits[4]; int dn=0;
    do {digits[dn++]=(char)('0'+scale%10);scale/=10;} while(scale && dn<4);
    while(dn && pos<cap-1) out[pos++]=digits[--dn];
    puts_(out,cap,&pos,"\n");
    puts_(out,cap,&pos,"iconstyle ");
    puts_(out,cap,&pos,(cfg && cfg->iconstyle[0]) ? cfg->iconstyle : "vector");
    puts_(out,cap,&pos,"\n");
    puts_(out,cap,&pos,"cooldown ");
    au32 secs=c->busy ? 0 : (c->cooldown_remaining_ms+999)/1000;
    char cd[10]; int cn=0;
    do {cd[cn++]=(char)('0'+secs%10);secs/=10;} while(secs && cn<10);
    while(cn && pos<cap-1)out[pos++]=cd[--cn];
    puts_(out,cap,&pos,"\n");
    int live = !c->busy && !c->faulted && c->linked_samples==3 ? c->linked_slot : -1;
#if !defined(ASCENT_CLASSIC_PAIR_RELEASE) && !defined(ASCENT_HOSTED)
    /* Other receiver builds retain their existing selection indicator. */
    live = c->has_target ? c->verified_cell : -1;
#endif
    int single = cfg && cfg->single_box;
    if (single && (live<0 || live>=c->n_cfg)) puts_(out,cap,&pos,"cell 0 - -\n");
    for (int k = 0; k < c->n_cfg; k++) {
        if (single && k!=live) continue;
        int ci = k;              /* index into configured cells */
        puts_(out, cap, &pos, (k == live) ? "cell 1 " : "cell 0 ");
        const char *glyph = (cfg && ci < cfg->n && cfg->cells[ci].glyph[0]) ? cfg->cells[ci].glyph : "-";
        if (!c->cells[ci].valid) {
            const au8 *bb=c->cells[ci].bbid;
            puts_(out,cap,&pos,(bb[0]|bb[1]|bb[2]|bb[3]) ? "- Unavailable\n" : "- -\n");
            continue;
        }
        if (cfg && cfg->glyph_only) {
            if (glyph[0]=='-') puts_(out,cap,&pos,"- -");
            else puts_(out,cap,&pos,glyph);
            puts_(out,cap,&pos,"\n");
            continue;
        }
        puts_(out,cap,&pos,single ? "-" : glyph); puts_(out,cap,&pos," ");
        /* label from the deployed config; fall back to the BbId if absent */
        const char *lbl = (cfg && ci < cfg->n && cfg->cells[ci].label[0]) ? cfg->cells[ci].label : 0;
        if (lbl) {
            puts_(out, cap, &pos, lbl);
        } else {
            const char *hex = "0123456789ABCDEF";
            const au8 *bb = c->cells[ci].bbid;
            for (int i = 0; i < 4; i++) {
                if (pos < cap - 1) out[pos++] = hex[bb[i] >> 4];
                if (pos < cap - 1) out[pos++] = hex[bb[i] & 0xF];
                if (i < 3 && pos < cap - 1) out[pos++] = ':';
            }
        }
        if (pos < cap - 1) out[pos++] = '\n';
    }
    out[pos < cap ? pos : cap - 1] = 0;
    return pos;
}
