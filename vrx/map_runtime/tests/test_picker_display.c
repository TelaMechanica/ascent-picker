#include "atest.h"
#include "../src/ascent_pickerbar.h"

static int ink_height(int width,int height,const char *text) {
    au32 pixels[456*90]={0};
    a_canvas cv={pixels,width,height};
    a_pbar_store bar={0};
    a_pbar_parse(&bar,text,strlen(text));
    bar.gx=bar.gy=0;
    bar.gw=bar.gh=1000;
    a_pbar_draw(&bar,&cv,width,height,0);
    int top=height,bottom=-1;
    for(int y=0;y<height;y++) for(int x=0;x<width;x++) {
        if(pixels[y*width+x]==pixels[0])continue;
        if(y<top)top=y;
        if(y>bottom)bottom=y;
    }
    return bottom>=top ? bottom-top+1 : 0;
}

int main(void) {
    SUITE("Picker receiver pixels");
    const char *short_label="show 1\ncell 0 - Bravo\n";
    const char *long_label="show 1\ncell 0 - LongNickname\n";
    CHECK(ink_height(456,90,short_label)>ink_height(456,48,short_label),"height changes label size");
    CHECK(ink_height(456,90,long_label)>ink_height(160,90,long_label),"width changes label size");
    CHECK(ink_height(160,90,long_label)>0,"narrow box keeps text");
    CHECK(ink_height(160,90,"show 1\ncell 0 star\n")>0,"glyph with no text paints");
    CHECK(ink_height(160,90,"show 1\ncell 0 - -\n")>0,"blank slot paints hyphen");
    CHECK(ink_height(160,90,"show 0\ncell 0 star\n")==0,"hidden stays transparent");
    return atest_report();
}
