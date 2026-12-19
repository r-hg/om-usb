import time, struct
from PIL import Image
from ep7twin import VRAM,PAGES,PLANES,SIZES,validate
class Mock:
    """Synthetic planes behind the exact same request gate. No device is opened."""
    def __init__(self,animate=False):
        self.cur=0
        self.hidden=0
        self.sid=0x108
        self.animate=animate
        self.start=time.monotonic()
        dc=bytearray(492)
        self.rec=bytearray(96)
        self.blobs={1:dc,2:struct.pack('<6I',*(VRAM+16*j for j in (2,3,4,5,0,1))),3:self.rec,7:bytes(12)}
        for i in range(3):
            b=(4,8,4)[i]
            struct.pack_into('<HHHH',dc,164*i,i,800,600,b)
            struct.pack_into('<H',dc,164*i+148,100*b)
            palette_data=bytearray(SIZES[4+i])
            palette_data[:12]=bytes((255,255,255,32,*( (246,187,38),(225,239,247),(19,39,64) )[i],32,73,205,166,24))
            self.blobs[4+i]=palette_data
            for buf in (0,1):
                j=2*PLANES[i]+buf
                struct.pack_into('<IIHHHH',self.rec,16*j,PAGES[j],PLANES[i],896,600,0,0)
                image=Image.new('L',(896,600),0)
                from PIL import ImageDraw
                draw=ImageDraw.Draw(image)
                if i==2:
                    draw.rectangle((0,0,719,479),fill=1)
                    draw.rectangle((0,68,719,69),fill=2)
                elif i==0:
                    draw.rectangle((262+buf*50,150,407+buf*50,298),outline=1,width=3)
                    draw.rectangle((26,418,164,451),fill=2)
                else:
                    draw.text((26,24),'EP7    /    MOCK SCREEN',fill=1,font_size=22)
                    draw.text((32,422),'OSD   %d'%buf,fill=1,font_size=18)
                self.blobs[8+2*i+buf]=image.tobytes()
    def __call__(self,op,params):
        i=validate(op,params)
        if i==0:
            if self.animate:
                self.cur=int((time.monotonic()-self.start)*4)%2
            return struct.pack('<BBHI',self.cur,0,self.hidden,self.sid)
        return self.blobs[i][params[3]:params[3]+params[4]]



