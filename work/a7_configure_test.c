#include <assert.h>
#include <stdbool.h>
#include <stdint.h>
#include <stdio.h>
#include <string.h>

static uint32_t regs[8][0x5e4/4];
static unsigned accesses, fail_at;
static bool ignore_write;

static bool reg(uint8_t port,uint16_t addr,bool write,uint32_t *value) {
    assert(port < 2 && addr < 0x5e4 && addr % 4 == 0);
    if (++accesses == fail_at) return false;
    if (write) {
        assert((port == 1 && addr == 0x7c && *value == 0x88943) ||
               (port == 0 && addr >= 0x5d8 && addr <= 0x5e0 && *value == 1));
        if (!ignore_write) regs[port][addr/4] = *value;
    } else *value = regs[port][addr/4];
    return true;
}

#include "A7-routing/a7_configure.h"

static unsigned char image[16384];
static uint32_t le16(const unsigned char *p) { return p[0] | ((uint32_t)p[1] << 8); }

static void load(void) {
    memset(regs,0,sizeof(regs));
    const unsigned bytes=le16(image+2);
    assert(le16(image) == 0x1516 && bytes == 4 + 7*8);
    for (unsigned i=4; i<bytes; i+=8) {
        uint32_t port=le16(image+i), word=le16(image+i+2);
        assert((port < 2 || (port >= 4 && port <= 7)) && word<0x5e4/4);
        regs[port][word]=le16(image+i+4) | (le16(image+i+6)<<16);
    }
    assert(regs[0][0x74/4]==0x00443013);
    for (unsigned p=1;p<=7;p++) {
        if (p==2 || p==3) continue;
        assert(regs[p][0x74/4]==((p<<24)|0x00783013));
        assert(regs[p][0x7c/4]==(p==1 ? 0x00088963 : 0));
    }
    regs[0][0]=0xc00812d8; regs[0][0x308/4]=16; regs[0][0x50c/4]=10;
    regs[0][0x68/4]=0x0052a410;
    regs[1][0x68/4]=0x0162a410;
    regs[0][0x508/4]=5U<<2;
    accesses=fail_at=0; ignore_write=false;
}
int main(void) {
    FILE *f=NULL;
    assert(fopen_s(&f,"work/A7-routing/a7_eeprom_bench_only.bin","rb")==0);
    assert(fread(image,1,sizeof(image),f)==sizeof(image) && fgetc(f)==EOF);
    fclose(f);
    for (size_t i=le16(image+2);i<sizeof(image);i++) assert(image[i]==0xff);
    load(); assert(configure());
    unsigned count=accesses;
    for (unsigned i=1;i<=count;i++) {load(); fail_at=i;assert(!configure());}
    load();ignore_write=true;assert(!configure());
    load();regs[0][0x308/4]=0;assert(!configure());
    load();regs[0][0]^=1;assert(!configure());
    for (unsigned upstream=1; upstream<=7; ++upstream) {
        load();regs[0][0x504/4]=upstream;assert(!configure());
    }
    load();regs[0][0x504/4]=1U<<6;assert(!configure());
    for (unsigned p=0; p<2; ++p) {
        load();regs[p][0x4c8/4]=2;assert(!configure());
    }
    for (unsigned mode=0;mode<64;mode++) {
        load(); regs[0][0x508/4]=mode<<2; assert(configure()==(mode==5));
    }
    load();regs[0][0x74/4]^=0x10;assert(!configure());
    load();regs[1][0x74/4]^=0x400;assert(!configure());
    load();regs[1][0x74/4]^=1UL<<18;assert(!configure());
    load();regs[1][0x74/4]^=1UL<<21;assert(!configure());
    load();regs[0][0x50c/4]^=8;assert(!configure());
    load();regs[1][0x68/4]^=1UL<<24;assert(!configure());
    for (unsigned p=0;p<2;p++) {
        load();regs[p][0x68/4]^=1UL<<16;assert(!configure());
        load();regs[p][0x68/4]^=1UL<<20;assert(!configure());
    }
    load();regs[0][0x68/4]|=1UL<<24;assert(!configure());
    load();regs[1][0x7c/4]^=2;assert(!configure());
    printf("EEPROM profile and all %u I2C fault locations checked\n",count);
}
