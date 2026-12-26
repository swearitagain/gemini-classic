using System;
using System.Drawing;
using System.Drawing.Drawing2D;
using System.Drawing.Imaging;
using System.IO;

class Badge {
    static void Star(Graphics g,int x,int y,float s,Color tone){
        var state=g.Save();g.TranslateTransform(x,y);g.ScaleTransform(s,s);
        using(var shape=new GraphicsPath())using(var fill=new SolidBrush(tone)){
            shape.StartFigure();
            shape.AddBezier(0,-90,10,-33,22,-18,77,0);
            shape.AddBezier(77,0,24,12,9,36,0,90);
            shape.AddBezier(0,90,-12,34,-19,15,-77,0);
            shape.AddBezier(-77,0,-22,-15,-11,-30,0,-90);
            shape.CloseFigure();g.FillPath(fill,shape);
        }
        g.Restore(state);
    }
    static void Main(string[] args){
        using(var image=new Bitmap(256,256,PixelFormat.Format32bppArgb))
        using(var g=Graphics.FromImage(image))
        using(var output=new BinaryWriter(File.Create(args[0]))){
            g.SmoothingMode=SmoothingMode.AntiAlias;
            using(var path=new GraphicsPath())
            using(var b=new LinearGradientBrush(new Rectangle(0,0,256,256),Color.FromArgb(67,113,222),Color.FromArgb(141,64,212),62f)){
                path.AddArc(4,4,116,116,180,90);path.AddArc(136,4,116,116,270,90);
                path.AddArc(136,136,116,116,0,90);path.AddArc(4,136,116,116,90,90);
                path.CloseFigure();g.FillPath(b,path);
            }
            Star(g,113,135,1f,Color.White);Star(g,187,64,.35f,Color.FromArgb(255,228,164));Star(g,185,184,.25f,Color.FromArgb(151,234,255));
            using(var png=new MemoryStream()){
                image.Save(png,ImageFormat.Png);
                output.Write(new byte[]{0,0,1,0,1,0,0,0,0,0,1,0,32,0});
                output.Write((int)png.Length);output.Write(22);output.Write(png.ToArray());
            }
        }
    }
}
