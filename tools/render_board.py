"""Render orthographic A7 PCB previews from an EAGLE/Fusion board and its embedded packages."""
import argparse
import hashlib
import math
from pathlib import Path
import xml.etree.ElementTree as ET

from PIL import Image, ImageDraw, ImageFont, PngImagePlugin

SCALE = 64                 # supersampled pixels per mm
FINAL_SCALE = 32
MARGIN = 1.75
BG = "#e6e8e7"
SILK = "#efece4"
GOLD = "#c9a65f"
MASK = "#202322"
SOLDER = "#afb5b0"
BODY_SIZE = {
    "B3U_1000P": (3.0, 2.5), "C0805_CORE": (2, 1.25),
    "PW24": (4.4, 7.8), "SM8_DCT_DRAFT": (2.0, 2.3),
    "VQFN20_REB": (3.0, 3.0), "RPW0010A": (2, 2), "RUA0042A": (3.5, 9),
}
IDENTITY = lambda x, y: (x, y)


def f(node, field):
    return float(node.get(field, 0))


def transform(x, y, rot):
    angle = math.radians(float(rot.split("R")[-1]))
    co, si = math.cos(angle), math.sin(angle)
    sign = -1 if "M" in rot else 1
    return lambda a, b: (x + sign * (co * a - si * b), y + si * a + co * b)


def arc(start, end, sweep):
    if abs(sweep) < 1e-8:
        return [start, end]
    x, y = start
    u, v = end
    theta = math.radians(sweep)
    cx = (x + u) / 2 - (v - y) / (2 * math.tan(theta / 2))
    cy = (y + v) / 2 + (u - x) / (2 * math.tan(theta / 2))
    t = math.atan2(y - cy, x - cx)
    radius = math.hypot(x - cx, y - cy)
    steps = max(2, math.ceil(abs(sweep) / 5))
    return [(cx + radius * math.cos(t + theta*i/steps), cy + radius * math.sin(t + theta*i/steps)) for i in range(steps + 1)]


def path(node):
    if node.tag == "wire":
        return arc((f(node,"x1"),f(node,"y1")), (f(node,"x2"),f(node,"y2")), f(node,"curve"))
    vertices = node.findall("vertex")
    points = []
    for a,b in zip(vertices,vertices[1:]+vertices[:1]):
        points.extend(arc((f(a,"x"),f(a,"y")), (f(b,"x"),f(b,"y")), f(a,"curve"))[:-1])
    return points


def rounded(x, y, u, v, radius=0):
    radius = min(radius, (u-x)/2, (v-y)/2)
    if radius <= 1e-8:
        return [(x,y),(u,y),(u,v),(x,v)]
    corners = [(u-radius,v-radius,0),(x+radius,v-radius,90),(x+radius,y+radius,180),(u-radius,y+radius,270)]
    return [(cx+radius*math.cos(math.radians(a+i*9)), cy+radius*math.sin(math.radians(a+i*9))) for cx,cy,a in corners for i in range(11)]


def smd(p, inset=0):
    a,b = f(p,"dx")/2-inset, f(p,"dy")/2-inset
    xf = transform(f(p,"x"), f(p,"y"), p.get("rot","R0"))
    return [xf(*q) for q in rounded(-a,-b,a,b,min(a,b)*f(p,"roundness")/100)]


def bounds(p):
    wires = p.findall("wire[@layer='51']")
    if wires:
        pts = [q for w in wires for q in path(w)]
        xs,ys=zip(*pts)
        return min(xs),min(ys),max(xs),max(ys)
    a,b = BODY_SIZE[p.get("name")]
    return -a/2,-b/2,a/2,b/2


def rect_vertices(r):
    x,y,u,v=(f(r,k) for k in ("x1","y1","x2","y2"))
    cx,cy=(x+u)/2,(y+v)/2
    xf=transform(cx,cy,r.get("rot","R0"))
    return [xf(a-cx,b-cy) for a,b in rounded(x,y,u,v)]


class View:
    def __init__(self, board, back):
        self.b, self.back = board, back
        self.packages = {(lib.get("name"),p.get("name")):p for lib in board.findall("libraries/library") for p in lib.findall("packages/package")}
        self.elements = board.findall("elements/element")
        self.contour = [q for w in board.findall("plain/wire[@layer='20']") for q in path(w)]
        xs,ys=zip(*self.contour)
        self.xmin,self.xmax,self.ymin,self.ymax=min(xs),max(xs),min(ys),max(ys)
        self.size=tuple(round((edge+2*MARGIN)*SCALE) for edge in (self.ymax-self.ymin,self.xmax-self.xmin))
        self.im=Image.new("RGB",self.size,BG)
        self.draw=ImageDraw.Draw(self.im)
        self.side_layer=16 if back else 1
        self.silk_layer=22 if back else 21
        self.mask_layer=30 if back else 29
        self.outline=Image.new("L",self.size,0)
        ImageDraw.Draw(self.outline).polygon([self.xy(*q) for q in self.contour],fill=255)

    def xy(self,x,y):
        return ((MARGIN+y-self.ymin)*SCALE,(MARGIN+(self.xmax-x if self.back else x-self.xmin))*SCALE)

    def pts(self, ls, xf):
        return [self.xy(*xf(*q)) for q in ls]

    def poly(self, ls, color, xf=IDENTITY):
        self.draw.polygon(self.pts(ls,xf),fill=color)

    def stroke(self,ls,width,color,xf=IDENTITY):
        points=self.pts(ls,xf)
        self.draw.line(points,fill=color,width=max(1,round(width*SCALE)),joint="curve")

    def font_text(self, node, color):
        # A rendered text stamp in the native local x/y coordinate system, with
        # the insertion point at the left of its baseline for the two A7 labels.
        size=f(node,"size")
        font=ImageFont.truetype("arial.ttf",round(size*SCALE/.72))
        text=node.text or ""
        left,top,right,bottom=font.getbbox(text,anchor="ls")
        ink=Image.new("L",(max(1,right-left+2),max(1,bottom-top+2)),0)
        ImageDraw.Draw(ink).text((1-left,1-top),text,font=font,anchor="ls",fill=255)
        tr=transform(f(node,"x"),f(node,"y"),node.get("rot","R0"))
        p=self.xy(*tr((left-1)/SCALE,-(top-1)/SCALE))
        q=self.xy(*tr(left/SCALE,-(top-1)/SCALE))
        r=self.xy(*tr((left-1)/SCALE,-top/SCALE))
        a,b=q[0]-p[0],r[0]-p[0]
        c,d=q[1]-p[1],r[1]-p[1]
        det=a*d-b*c
        mask=ink.transform(self.size,Image.Transform.AFFINE,(d/det,-b/det,(b*p[1]-d*p[0])/det,-c/det,a/det,(c*p[0]-a*p[1])/det),Image.Resampling.BILINEAR)
        self.im.paste(color,(0,0,*self.size),mask)

    def silk(self,node,xf):
        if node.tag in ("polygon","rectangle"):
            ls=path(node) if node.tag=="polygon" else rect_vertices(node)
            self.poly(ls,SILK,xf)
            if node.tag=="polygon" and f(node,"width"):
                self.stroke(ls+[ls[0]],f(node,"width"),SILK,xf)
        elif node.tag=="wire":
            self.stroke(path(node),f(node,"width"),SILK,xf)
        elif node.tag=="circle":
            g=[(f(node,"x")+f(node,"radius")*math.cos(i*math.pi/24),f(node,"y")+f(node,"radius")*math.sin(i*math.pi/24)) for i in range(49)]
            self.stroke(g,f(node,"width"),SILK,xf)
        elif node.tag=="text" and xf is IDENTITY:
            self.font_text(node,SILK)

    def exposed_pad(self, p, xf, pkg):
        # Default SMD lands are open in mask. Explicit stop=no footprints
        # (U1/U47) use their own mask apertures and copper extensions.
        if p.get("stop")!="no":
            self.poly(smd(p),GOLD,xf)
            return
        if pkg.get("name")=="DMQ0006A":
            self.poly(smd(p),GOLD,xf)
            return
        # Other custom lands can have dedicated mask apertures drawn separately.

    def bare(self):
        self.poly(self.contour,MASK)
        for w in self.b.findall(f"signals/signal/wire[@layer='{self.side_layer}']"):
            self.stroke(path(w),f(w,"width"),"#2b2e2d")
        for v in self.b.findall("signals/signal/via"):
            x,y=self.xy(f(v,"x"),f(v,"y"));r=f(v,"drill")*SCALE/2
            self.draw.ellipse((x-r-1,y-r-1,x+r+1,y+r+1), fill="#353836")
            self.draw.ellipse((x-r,y-r,x+r,y+r),fill="#171a18")
        for e in self.elements:
            rot=e.get("rot","R0");xf=transform(f(e,"x"),f(e,"y"),rot)
            pkg=self.packages[e.get("library"),e.get("package")]
            mirrored="M" in rot
            native=17-self.side_layer if mirrored else self.side_layer
            mask=(59-self.mask_layer) if mirrored else self.mask_layer
            for p in pkg.findall(f"smd[@layer='{native}']"):
                self.exposed_pad(p,xf,pkg)
            if pkg.get("name")=="RPW0010A":
                for p in pkg.findall(f"polygon[@layer='{mask}']"):
                    ring=path(p);self.poly(ring,GOLD,xf);self.stroke(ring+[ring[0]],f(p,"width"),GOLD,xf)
            silk=43-self.silk_layer if mirrored else self.silk_layer
            for node in pkg:
                if node.get("layer")==str(silk):
                    self.silk(node,xf)
        for p in self.b.findall(f"plain/polygon[@layer='{self.mask_layer}']"):
            # A7's explicit stop opening over the mounting-notch ground copper.
            ring=path(p);self.poly(ring,GOLD);self.stroke(ring+[ring[0]],f(p,"width"),GOLD)
        for node in self.b.find("plain"):
            if node.get("layer")==str(self.silk_layer):
                self.silk(node,IDENTITY)
        self.im=Image.composite(self.im,Image.new("RGB",self.size,BG),self.outline)
        self.draw=ImageDraw.Draw(self.im)

    def socket(self,xf,pkg):
        # Top view of the stamped 101019966912A shell, referenced to its two
        # solder-tail rows. Outline dimensions are from Amphenol C10101996.
        self.poly(rounded(-6.75,-1.025,6.75,13.625,.20),"#454945",xf)
        for i in range(110):
            y=-1.00+14.6*i/110
            tone=round(174+22*math.sin(math.pi*(i+10)/130))
            self.poly(rounded(-6.67,y,6.67,y+14.6/110+.012),(tone,tone+3,tone+4),xf)
        # Finger notch at the card entry exposes the front row of contacts.
        notch=[(-4.32,-1.04),(-3.8,.04),(-3.4,.55)]+[(3.4*math.cos(math.pi-i*math.pi/32),.55+1.03*math.sin(i*math.pi/32)) for i in range(33)]+[(3.8,.04),(4.32,-1.04)]
        self.poly(notch,"#323735",xf);self.stroke(notch,.07,"#626866",xf)
        for p in pkg.findall('smd'):
            if f(p,"y")==-.45:
                x=f(p,"x");self.poly(rounded(x-.135,-.95,x+.135,.51,.06),"#bca470",xf)
        for x,y,u,v in [(-3.62,4.0,3.55,5.45),(-3.67,6.04,3.58,6.88),(-3.8,8.72,-.35,9.78),(.15,8.72,3.6,9.78),(-5.92,2.12,-5.56,10.85)]:
            self.poly(rounded(x,y,u,v,.18),"#535958",xf)
            self.poly(rounded(x+.09,y+.07,u-.06,v-.09,.12),"#949b96",xf)
        for i in range(8):
            a=-3.1+i*.89
            self.poly(rounded(a,4.13,a+.22,5.05,.05),"#c1ae86",xf)
        self.stroke([(-6.62,-.88),(-6.62,13.50),(6.61,13.50)],.08,"#dedfda",xf)
        self.stroke([(-5.50,2.15),(-5.50,9.9),(-5.12,10.94)],.14,"#d8dad6",xf)

    def assemble(self):
        for e in self.elements:
            rot=e.get("rot","R0");nm=e.get("package");ref=e.get("name")
            # Edge fingers and unpopulated service lands have no package body or solder.
            if nm in ("MKEY", "SERVICE_POGO_3X_2P50") or e.get("populate") == "no" or ("M" in rot)!=self.back:
                continue
            pkg=self.packages[e.get("library"),nm]
            xf=transform(f(e,"x"),f(e,"y"),rot)
            for pad in pkg.findall("smd[@layer='1']"):
                self.poly(smd(pad,min(.035,f(pad,"dx")*.1,f(pad,"dy")*.1)),SOLDER,xf)
            if nm=="SDX":
                self.socket(xf,pkg)
                continue
            x,y,u,v=bounds(pkg)
            if nm in ("C0402","C0603","C0805_CORE","PCAN1206"):
                self.poly(rounded(x,y,u,v,.07),SOLDER,xf)
                band=(u-x)*.19
                self.poly(rounded(x+band,y+.018,u-band,v-.018,.045),"#a18a68" if ref.startswith("C") else "#292c2c",xf)
                continue
            if nm=="APHHS1005LCGCK":
                self.poly(rounded(x,y,u,v,.04),"#d5d6bc",xf)
                self.poly(rounded(x+.19,y+.08,u-.20,v-.08,.04),"#90a786",xf)
                continue
            if nm=="B3U_1000P":
                self.poly(rounded(x,y,u,v,.12),"#3c4140",xf)
                self.poly(rounded(x+.13,y+.10,u-.13,v-.10,.16),"#b4bab6",xf)
                r=.75
                self.poly(rounded(-r,-r,r,r,r),"#494c47",xf)
                self.poly(rounded(-r+.08,-r+.09,r-.08,r-.07,r-.10),"#656861",xf)
                continue
            if nm=="TFM201610ALM":
                self.poly(rounded(x,y,u,v,.19),"#585857",xf)
                self.poly(rounded(x+.08,y+.08,u-.08,v-.08,.12),"#63625d",xf)
                continue
            if nm == "T58_A0_3216_10":
                # The T58 marks its anode at terminal 1. Mirror the stripe with the body.
                self.poly(rounded(x,y,u,v,.10), "#302f2c", xf)
                anode_x = f(pkg.find("smd[@name='1']"), "x")
                self.poly(rounded(anode_x-.09,y+.09,anode_x+.09,v-.09,.02), "#d4d0c1", xf)
                continue
            radius=min(.13,(u-x)/7,(v-y)/7)
            self.poly(rounded(x,y,u,v,radius),"#232725",xf)
            self.poly(rounded(x+.05,y+.05,u-.05,v-.05,radius*.65),"#383c39",xf)
            # Subtle bevels model the molded edges without inventing part markings.
            self.stroke([(x+radius,v-.045),(u-radius,v-.045)],.048,"#4b504c",xf)
            self.stroke([(x+.045,y+radius),(x+.045,v-radius)],.038,"#434844",xf)
            self.stroke([(x+radius,y+.037),(u-radius,y+.037)],.040,"#272b29",xf)
            pin=pkg.find("smd[@name='1']")
            if pin is not None and min(u-x,v-y)>1.3:
                a=x+.23 if f(pin,"x")<0 else u-.23;b=y+.23 if f(pin,"y")<0 else v-.23
                r=.075
                self.poly(rounded(a-r,b-r,a+r,b+r,r),"#696e69",xf)

    def save(self,dest,board_name,board_hash,assembly):
        out=self.im.resize(tuple(round(v*FINAL_SCALE/SCALE) for v in self.size),Image.Resampling.LANCZOS)
        info=PngImagePlugin.PngInfo()
        info.add_text("Source board",board_name)
        info.add_text("Board SHA256",board_hash)
        info.add_text("View",("assembled" if assembly else "bare")+" "+("back" if self.back else "front"))
        info.add_text("Projection","Orthographic; 32 px/mm; 1.75 mm margin; CAD-derived illustrative materials and package bodies")
        out.save(dest,pnginfo=info,dpi=(FINAL_SCALE*25.4,FINAL_SCALE*25.4))
        with Image.open(dest) as check:
            check.verify()


def main():
    ap=argparse.ArgumentParser(description=__doc__)
    ap.add_argument("board",type=Path)
    ap.add_argument("output_dir",type=Path)
    args=ap.parse_args()
    data=args.board.read_bytes();board=ET.fromstring(data).find(".//board")
    digest=hashlib.sha256(data).hexdigest()
    args.output_dir.mkdir(exist_ok=True,parents=True)
    for back in (False,True):
        view=View(board,back)
        view.bare()
        side="back" if back else "front"
        for assembly in (False,True):
            if assembly:
                view.assemble()
            stem="assembled" if assembly else "bare"
            target=args.output_dir/f"{args.board.stem}-{stem}-{side}.png"
            view.save(target,args.board.name,digest,assembly)
            print(target)


if __name__=="__main__":
    main()
