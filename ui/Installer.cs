using System;
using System.Collections.Generic;
using System.Drawing;
using System.Drawing.Drawing2D;
using System.IO;
using System.Linq;
using System.Text;
using System.Threading.Tasks;
using System.Windows.Forms;

internal static class Style {
    public static readonly Color Ink=Color.FromArgb(32,32,58), Muted=Color.FromArgb(89,91,116),
        Line=Color.FromArgb(224,224,236), Violet=Color.FromArgb(92,68,207), Green=Color.FromArgb(17,115,91),
        Warn=Color.FromArgb(163,82,15), Error=Color.FromArgb(175,53,72);
    public static GraphicsPath Box(Rectangle r,int radius) {
        int d=2*radius;
        var a=new GraphicsPath();
        a.AddArc(r.X,r.Y,d,d,180,90);a.AddArc(r.Right-d,r.Y,d,d,270,90);
        a.AddArc(r.Right-d,r.Bottom-d,d,d,0,90);a.AddArc(r.X,r.Bottom-d,d,d,90,90);
        a.CloseFigure();return a;
    }
    public static void Fill(Graphics g,Rectangle r,int radius, Color fill,Color? border) {
        r.Width--;r.Height--;
        using(var path=Box(r,radius)){
            using(var b=new SolidBrush(fill))g.FillPath(b,path);
            if(border.HasValue)using(var p=new Pen(border.Value))g.DrawPath(p,path);
        }
    }
    public static void Text(Graphics g,string value,Font font,Color color,Rectangle bounds,bool middle=false){
        TextRenderer.DrawText(g,value,font,bounds,color,TextFormatFlags.NoPrefix|TextFormatFlags.SingleLine|
            TextFormatFlags.VerticalCenter|TextFormatFlags.NoPadding|TextFormatFlags.EndEllipsis|
            (middle?TextFormatFlags.HorizontalCenter:TextFormatFlags.Left));
    }
}
internal sealed class CommandButton:Button {
    readonly bool main;
    bool hover,down;
    internal CommandButton(string text,bool primary=false){
        main=primary;Text=text;FlatStyle=FlatStyle.Flat;FlatAppearance.BorderSize=0;
        TabStop=true;Cursor=Cursors.Hand;BackColor=Color.White;
        SetStyle(ControlStyles.AllPaintingInWmPaint|ControlStyles.UserPaint|ControlStyles.OptimizedDoubleBuffer,true);
    }
    protected override void OnMouseEnter(EventArgs e){base.OnMouseEnter(e);hover=true;Invalidate();}
    protected override void OnMouseLeave(EventArgs e){base.OnMouseLeave(e);hover=down=false;Invalidate();}
    protected override void OnMouseDown(MouseEventArgs e){base.OnMouseDown(e);down=true;Invalidate();}
    protected override void OnMouseUp(MouseEventArgs e){base.OnMouseUp(e);down=false;Invalidate();}
    protected override void OnPaint(PaintEventArgs e){
        var g=e.Graphics;
        g.Clear(BackColor);g.SmoothingMode=SmoothingMode.AntiAlias;
        var fill=main?(down?Color.FromArgb(65,44,174):hover?Color.FromArgb(76,53,191):Style.Violet):
                         (down?Color.Lavender:hover?Color.FromArgb(245,243,255):Color.White);
        Style.Fill(g,ClientRectangle,Height/4,Enabled?fill:Color.FromArgb(241,242,249),main?(Color?)null:Style.Line);
        Style.Text(g,Text,Font,!Enabled?Style.Muted:main?Color.White:Style.Ink,ClientRectangle,true);
        if(Focused&&ShowFocusCues) ControlPaint.DrawFocusRectangle(g,Rectangle.Inflate(ClientRectangle,-5,-5));
    }
}

internal sealed class Installer:Form {
    readonly TextBox folder=new TextBox{BorderStyle=BorderStyle.None,AccessibleName="基米安装目录",BackColor=Color.White,ForeColor=Style.Ink};
    readonly CheckBox voice=new CheckBox{Text="同时安装角色语音",Checked=true,FlatStyle=FlatStyle.System,Cursor=Cursors.Hand};
    readonly CommandButton browse=new CommandButton("浏览…"),primary=new CommandButton("一键安装",true),more=new CommandButton("更多  ▾");
    readonly LinkLabel details=new LinkLabel{Text="检测详情",LinkColor=Style.Violet,ActiveLinkColor=Style.Violet,
        LinkBehavior=LinkBehavior.HoverUnderline,TextAlign=ContentAlignment.MiddleRight,TabStop=true};
    readonly Label summary=new Label{AutoEllipsis=true,TextAlign=ContentAlignment.MiddleLeft,UseMnemonic=false,BackColor=Color.White};
    readonly ToolTip tips=new ToolTip();
    readonly Dictionary<int,Font> fonts=new Dictionary<int,Font>();
    readonly string bundled;
    readonly Image avatar;
    readonly StringBuilder log=new StringBuilder();
    string pack,verb="check",heading="",lastChecked="";
    Report report;
    Color tint=Style.Muted;
    bool busy,changing;
    float scale=1;
    static string Clean(string text){return (text??"").Trim().Trim('"').Trim();}
    static string ActionName(string op){
        switch(op){case "install":return "安装或更新";case "repair":return "修复";case "height":return "调整身高";
            case "uninstall":return "卸载";case "undo":return "撤销上次变更";default:return "检测";}
    }
    internal Installer(string app,string chosen,string initial){
        Text="Gemini 皮肤安装器";
        Icon=System.Drawing.Icon.ExtractAssociatedIcon(Application.ExecutablePath);
        AutoScaleMode=AutoScaleMode.None;
        FormBorderStyle=FormBorderStyle.FixedSingle;MaximizeBox=false;StartPosition=FormStartPosition.CenterScreen;
        BackColor=Color.White;ForeColor=Style.Ink;DoubleBuffered=true;AllowDrop=true;
        using(var input=RuntimeFiles.Resource("portrait.png")??RuntimeFiles.Resource("badge.png")){
            if(input!=null)using(var img=Image.FromStream(input))avatar=new Bitmap(img);
        }
        bundled=initial??"";pack=chosen??"";folder.Text=app??"";
        KeyPreview=true;
        Controls.AddRange(new Control[]{folder,browse,voice,primary,more,details,summary});
        ApplyScale(1);
        browse.Click+=(s,e)=>PickFolder();
        more.Click+=(s,e)=>Options();
        details.LinkClicked+=(s,e)=>Explain();
        primary.Click+=async (s,e)=>await Action(verb);
        folder.Enter+=(s,e)=>Invalidate();
        folder.Leave+=(s,e)=>{FitFolder();Invalidate();};
        folder.TextChanged+=(s,e)=>{FitFolder();if(!changing&&!busy){report=null;Render();}};
        folder.KeyDown+=async (s,e)=>{if(e.KeyCode==Keys.Enter){e.SuppressKeyPress=true;await Action("check");}};
        voice.CheckedChanged+=async (s,e)=>{if(!busy&&!changing&&report!=null)await Action("check");};
        DragEnter+=(s,e)=>{if(!busy&&e.Data.GetDataPresent(DataFormats.FileDrop))e.Effect=DragDropEffects.Copy;};
        DragDrop+=async (s,e)=>{
            if(busy)return;
            var paths=e.Data.GetData(DataFormats.FileDrop) as string[];
            if(paths==null||paths.Length!=1)return;
            string f=paths[0];
            if(File.Exists(f)&&f.EndsWith(".gmpack",StringComparison.OrdinalIgnoreCase))pack=f;
            else {string loc=Core.FindApp(f);if(loc==""){Notify("请拖入基米目录、启动器或 .gmpack 皮肤包。");return;}folder.Text=loc;}
            report=null;await Action("check");
        };
        FormClosing+=(s,e)=>{if(busy&&e.CloseReason==CloseReason.UserClosing){e.Cancel=true;summary.Text="操作尚未完成，请稍后再关闭。";}};
        KeyDown+=async(s,e)=>{if(e.KeyCode==Keys.F5&&!busy){e.Handled=true;await Action("check");}};
        Shown+=async(s,e)=>{
            using(var g=CreateGraphics()) ApplyScale(g.DpiX/96f);
            CenterToScreen();more.Focus();FitFolder();await Action("check");
        };
        Render();
    }
    int D(int n){return (int)Math.Round(n*scale);}
    Rectangle R(int x,int y,int w,int h){return new Rectangle(D(x),D(y),D(w),D(h));}
    Font F(int n,bool bold=false){
        int id=bold?-D(n):D(n);
        if(!fonts.ContainsKey(id))fonts[id]=new Font("Microsoft YaHei UI",D(n),bold?FontStyle.Bold:FontStyle.Regular,GraphicsUnit.Pixel);
        return fonts[id];
    }
    void FitFolder(){
        int size=14;
        while(size>10 && TextRenderer.MeasureText(folder.Text,F(size)).Width>folder.Width-D(5)) size--;
        folder.Font=F(size); folder.Top=D(147)-folder.Height/2;
        tips.SetToolTip(folder,folder.Text);
        if(!folder.Focused){folder.Select(0,0);if(folder.IsHandleCreated)folder.ScrollToCaret();}
    }
    internal void ApplyScale(float factor){
        var work=Screen.FromControl(this).WorkingArea;
        scale=Math.Max(.8f,Math.Min(factor,Math.Min((work.Width-40)/506f,(work.Height-84)/372f)));
        // WinForms can keep an equivalent Font when DPI is unchanged. Keep the
        // small font cache alive until all child handles have been destroyed.
        SuspendLayout();
        Font=F(14);ClientSize=new Size(D(506),D(372));
        folder.Bounds=R(39,133,318,24);
        FitFolder();
        browse.Bounds=R(382,126,98,42);
        voice.Bounds=R(27,178,234,32);details.Bounds=R(381,178,98,32);
        summary.Bounds=R(47,252,430,38);summary.ForeColor=Style.Muted;summary.Font=F(13);
        primary.Bounds=R(26,304,349,46);primary.Font=F(16,true);
        more.Bounds=R(386,304,94,46);
        ResumeLayout();Invalidate(true);
    }
    protected override void WndProc(ref Message m){
        base.WndProc(ref m);
        if(m.Msg==0x2e0 && !IsDisposed && fonts!=null)ApplyScale((m.WParam.ToInt32()&65535)/96f);
    }
    protected override void Dispose(bool disposing){
        if(disposing){tips.Dispose();if(avatar!=null)avatar.Dispose();}
        base.Dispose(disposing);
        if(disposing)foreach(var f in fonts.Values)f.Dispose();
    }
    protected override void OnPaint(PaintEventArgs e){
        base.OnPaint(e);
        var g=e.Graphics;g.SmoothingMode=SmoothingMode.AntiAlias;
        using(var b=new LinearGradientBrush(R(0,0,506,86),Color.FromArgb(244,244,255),Color.FromArgb(250,247,255),12f))g.FillRectangle(b,R(0,0,506,86));
        var badge=R(26,14,58,58);
        if(avatar!=null){
            var before=g.Save();
            using(var path=Style.Box(badge,D(16)))g.SetClip(path);
            g.InterpolationMode=InterpolationMode.HighQualityBicubic;
            using(var bg=new SolidBrush(Color.FromArgb(222,216,255)))g.FillRectangle(bg,badge);
            g.DrawImage(avatar,badge);g.Restore(before);
        }else g.DrawIcon(Icon,badge);
        Style.Text(g,"Gemini 皮肤安装器",F(20,true),Style.Ink,R(99,13,251,33));
        Style.Text(g,"黑夜君临  ·  基米自制皮肤",F(13),Style.Muted,R(100,46,270,23));
        string version=(report==null||String.IsNullOrEmpty(report.packageVersion))?Build.Version:report.packageVersion;
        Style.Text(g,"v"+version,F(13,true),Style.Violet,R(386,28,94,30),true);
        if(version!=Build.Version) Style.Text(g,"程序 "+Build.Version,F(10),Style.Muted,R(358,54,122,18),true);
        Style.Text(g,"基米安装目录",F(14,true),Style.Ink,R(26,95,220,26));
        Style.Fill(g,R(26,126,344,42),D(9),Color.White,folder.Focused?Style.Violet:Style.Line);
        using(var rule=new Pen(Style.Line))g.DrawLine(rule,D(26),D(217),D(480),D(217));
        using(var dot=new SolidBrush(tint))g.FillEllipse(dot,R(28,236,10,10));
        Style.Text(g,heading,F(15,true),Style.Ink,R(47,224,432,31));
    }
    void Notify(string message){ MessageBox.Show(this,message,Text,MessageBoxButtons.OK,MessageBoxIcon.Information); }
    void State(string name,string note,string action,string label,Color accent){
        heading=name;summary.Text=note;tint=accent;verb=action;
        primary.Text=primary.AccessibleName=label;
        tips.SetToolTip(summary,note);
        Invalidate();
    }
    internal void Present(Report result){
        report=result;lastChecked=Clean(folder.Text);
        Render();
    }
    void Render(){
        bool hasPack=File.Exists(pack);
        browse.Enabled=more.Enabled=primary.Enabled=!busy;folder.ReadOnly=busy;
        details.Enabled=!busy&&(report!=null||log.Length>0);
        voice.Enabled=!busy&&hasPack&&(report==null||report.voiceAvailable||!report.ok);
        if(busy)return;
        string dir=Clean(folder.Text);
        if(!hasPack){State("选择 Gemini 皮肤包","拖入或选择签名的 .gmpack 文件。","pack","选择皮肤包",Style.Violet);return;}
        if(dir==""){State("选择基米目录","选择包含 Launcher 的文件夹，或把启动器拖进来。","browse","选择目录",Style.Violet);return;}
        var r=report;
        if(r==null){State("等待检测","按 Enter 或点击下方按钮，检查目录和皮肤包。","check","检测目录",Style.Violet);return;}
        if(r.writeBlocked){State("请先退出游戏和启动器","包括托盘里的基米启动器。退出后再点「重新检测」。","check","重新检测",Style.Warn);return;}
        if(!r.ok || r.status=="更新包无效"){
            bool invalid=r.status=="更新包无效";
            State(r.status??"检测失败",r.message,invalid?"pack":"check",invalid?"重新选择皮肤包":"重新检测",Style.Error);return;
        }
        string target="基米 "+r.gameVersion+"   ·   "+r.slot;
        if(r.canRepair && !r.canInstall) State(r.registrationOnly?"姿态登记缺失":"需要修复",r.message,"repair",r.registrationOnly?"补回登记":"一键修复",Style.Warn);
        else if(r.canInstall){
            bool fresh=String.IsNullOrEmpty(r.installedVersion)||r.installedVersion=="未安装"||r.installedVersion=="—";
            bool add= !fresh&&r.installedVersion==r.packageVersion;
            State(fresh?"可以安装":add?"可以补装语音":"发现可用更新",target+(fresh?"":"   ·   已装 "+r.installedVersion),"install",
                fresh?"一键安装":add?"补装语音":"更新至 "+r.packageVersion,Style.Green);
        }
        else if(r.status=="已安装")State("已安装  ·  "+r.slot,"按 F5 打开衣柜，在「自制」选择 Gemini皮肤。语音在「体态与声音」中单独选择。","check","重新检测",Style.Green);
        else State(r.status,r.message,"check","重新检测",Style.Warn);
    }

    bool HeightAvailable(){
        return report!=null && report.ok && !report.writeBlocked && report.status=="已安装" &&
            !String.IsNullOrEmpty(report.heightMode) && report.heightMode!="keep" &&
            !String.IsNullOrEmpty(report.heightKey);
    }
    async Task ShowLighting(){
        if(busy || report==null || lastChecked!=Clean(folder.Text) || !File.Exists(pack))return;
        string target=lastChecked,file=pack;
        bool include=voice.Checked;
        busy=true; Render();UseWaitCursor=true;
        try{
            var diagnosis=await Task.Run(()=>Core.Invoke("diagnose",target,include,file));
            if(IsDisposed)return;
            UseWaitCursor=false;
            Record(diagnosis);
            string mode=diagnosis.gpuMode;
            if(!diagnosis.ok || (mode!="low"&&mode!="reset")){
                MessageBox.Show(this,diagnosis.message,"衣柜调光检查",MessageBoxButtons.OK,MessageBoxIcon.Information);
                return;
            }
            string question=mode=="low"?
                "是否仅将这个游戏设为优先使用节能显卡？设置会保留，直到你在本菜单还原。":
                "是否还原为 Windows 默认选择显卡？";
            var decision=MessageBox.Show(this,diagnosis.message+"\r\n\r\n"+question,"衣柜调光检查",
                MessageBoxButtons.YesNo,MessageBoxIcon.Question,MessageBoxDefaultButton.Button2);
            if(decision!=DialogResult.Yes)return;
            UseWaitCursor=true;
            var result=await Task.Run(()=>Core.InvokeConfirmed(mode,target,include,file,diagnosis));
            if(IsDisposed)return;
            UseWaitCursor=false;Record(result);Notify(result.message);
        }catch(Exception ex){if(!IsDisposed)Notify(ex.Message);}
        finally{busy=false;if(!IsDisposed){UseWaitCursor=false;Render();}}
    }
    void Options(){
        var menu=new ContextMenuStrip{Font=F(14),ShowImageMargin=false};
        menu.Closed+=(s,e)=>BeginInvoke(new Action(()=>menu.Dispose()));
        Add(menu,"重新检测","check",true);
        Add(menu,"选择离线包…","pack",true);
        if(pack!=bundled&&File.Exists(bundled))Add(menu,"使用原有皮肤包","reset",true);
        menu.Items.Add(new ToolStripSeparator());
        bool safe=report!=null&&report.ok&&!report.writeBlocked;
        Add(menu,"衣柜调光检查…","light",report!=null && File.Exists(pack));
        if(HeightAvailable())Add(menu,report.heightText+"…","height",true);
        menu.Items.Add(new ToolStripSeparator());
        Add(menu,report.registrationOnly?"仅补回姿态登记":"修复","repair",safe&&report.canRepair);
        Add(menu,"撤销上次变更","undo",safe&&report.canUndo);
        Add(menu,"卸载 Gemini","uninstall",safe&&report.canUninstall);
        menu.Items.Add(new ToolStripSeparator());
        Add(menu,"关于与许可","about",true);
        menu.Show(more,new Point(more.Width,0),ToolStripDropDownDirection.AboveLeft);
    }
    void Add(ContextMenuStrip m,string label,string action,bool enable){
        var i=m.Items.Add(label);
        i.Enabled=enable;i.Click+=async(s,e)=>await Action(action);
    }
    void Explain(bool about=false){
        using(var d=new Form{Text=about?"关于与许可":"检测详情",StartPosition=FormStartPosition.CenterParent,
            Size=new Size(D(554),D(398)),MinimizeBox=false,MaximizeBox=false,ShowInTaskbar=false}){
            var box=new TextBox{ReadOnly=true,Multiline=true,WordWrap=true,ScrollBars=ScrollBars.Vertical,
                Dock=DockStyle.Fill,BackColor=Color.White,BorderStyle=BorderStyle.None,ForeColor=Style.Ink,Font=F(14)};
            d.BackColor=Color.White;d.Padding=new Padding(D(16));d.Controls.Add(box);
            box.Text=about?RuntimeFiles.Notice():log.ToString();
            if(!about){box.SelectionStart=box.TextLength;box.ScrollToCaret();}
            d.ShowDialog(this);
        }
    }
    async void PickFolder(){
        using(var dlg=new FolderBrowserDialog{Description="选择基米整合包目录（包含 Launcher）",ShowNewFolderButton=false}){
            if(Directory.Exists(Clean(folder.Text)))dlg.SelectedPath=Clean(folder.Text);
            if(dlg.ShowDialog(this)!=DialogResult.OK)return;
            folder.Text=dlg.SelectedPath;
        }
        report=null;await Action("check");
    }
    void Record(Report r){
        if(log.Length>130000)log.Clear();
        log.AppendLine(DateTime.Now.ToString("HH:mm:ss")+"    "+r.status).AppendLine(r.message);
        log.AppendLine("皮肤包  "+(pack==bundled?"默认包":pack));
        if(r.items!=null)foreach(var item in r.items)if(item!=null)
            log.AppendLine(item.name+"  ·  "+item.state+"    "+item.detail);
        if(r.logs!=null)foreach(var item in r.logs)log.AppendLine(item);
        log.AppendLine();
    }
    bool Confirm(string op){
        string note=op=="height"?report.heightText+"。\r\n只改当前穿戴 Gemini 的搭配。切换外观时，衣柜会沿用该搭配的身高。"+
            (report.heightMode=="follow"?"":"\r\n99% 为原版送葬者的身高。可在衣柜「调整」中点「自带」恢复跟随英雄。")+
            "\r\n操作前会备份，可用「撤销上次变更」还原。":
            op=="uninstall"?"请先在衣柜切回其他外观和原声。将移除受管的 Gemini 外观和语音。":
            op=="undo"?"按上次备份还原文件。如果此后有其他改动，将暂停还原。":
            op=="repair"&&report.registrationOnly?"仅补回已安装皮肤的姿态登记。保留模型、姿态文件、语音和当前版本。":
            op=="repair"?"将修复本套文件。若检测到其他自制皮肤丢失姿态登记，也会一并备份并补登。":
            "将安装或更新 Gemini 皮肤，变更前会自动备份。";
        if(op=="install"&&report.registrationOnly) note+="\r\n同时补回其他已装皮肤缺失的姿态登记。";
        if(op=="install"||op=="repair"&&!report.registrationOnly) note+="\r\n"+(voice.Checked&&report.voiceAvailable?"同步安装角色语音。":"保留现有语音。");
        note+="\r\n\r\n"+report.app+"\r\n"+report.slot+"    皮肤包 v"+report.packageVersion;
        return MessageBox.Show(this,note,ActionName(op)+" · Gemini 皮肤安装器",MessageBoxButtons.OKCancel,MessageBoxIcon.Information,
            MessageBoxDefaultButton.Button2)==DialogResult.OK;
    }
    async Task Action(string op){
        if(busy)return;
        if(op=="browse"){PickFolder();return;}
        if(op=="about"){Explain(true);return;}
        if(op=="light"){await ShowLighting();return;}
        if(op=="reset"||op=="pack"){
            if(op=="reset")pack=bundled;
            else using(var f=new OpenFileDialog{Filter="Gemini 离线包 (*.gmpack)|*.gmpack",CheckFileExists=true,RestoreDirectory=true}){
                if(f.ShowDialog(this)!=DialogResult.OK)return;
                pack=f.FileName;
            }
            report=null;op="check";
        }
        string target=Clean(folder.Text);
        if(target.Length==0||!File.Exists(pack)){report=null;Render();return;}
        if(op!="check"){
            var r=report;
            if(r==null||!r.ok||r.writeBlocked||lastChecked!=target||
               !(op=="install"&&r.canInstall||op=="repair"&&r.canRepair||op=="undo"&&r.canUndo||op=="height"&&HeightAvailable()||op=="uninstall"&&r.canUninstall))
                {await Action("check");return;}
            if(!Confirm(op))return;
        }
        bool include=voice.Checked;
        string file=pack;
        busy=true;Render();UseWaitCursor=true;
        State(op=="check"?"正在检测":"正在"+ActionName(op),op=="check"?"正在核对签名、版本和衣柜状态。":"请保持游戏和启动器关闭。",op,"请稍候…",Style.Violet);
        try {
            var approved=report;
            var r=await Task.Run(()=>Core.InvokeConfirmed(op,target,include,file,approved));
            if(IsDisposed)return;
            Record(r);
            if(op!="check"&&r.ok){
                var post=await Task.Run(()=>Core.Invoke("check",target,include,file));
                if(IsDisposed)return;
                Record(post);r=post;
                if(post.ok&&!post.writeBlocked&&op!="install")Notify(ActionName(op)+"已完成。\r\n"+(op=="height"?"衣柜搭配已回读核对。":post.message));
            }
            report=r;lastChecked=target;
            if(r.ok&&!r.voiceAvailable && !String.IsNullOrEmpty(r.packageVersion)){changing=true;voice.Checked=false;changing=false;}
        } catch(Exception ex){
            report=new Report{status="操作未完成",message=ex.Message};
            Record(report);
        } finally {
            busy=false;
            if(!IsDisposed){UseWaitCursor=false;Render();}
        }
    }
}
