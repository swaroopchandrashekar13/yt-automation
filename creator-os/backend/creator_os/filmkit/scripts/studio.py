"""Fatal Flaws Studio. No network calls, credentials or publishing actions."""
from pathlib import Path
import argparse, json, math, os, re, shutil, subprocess, sys, tempfile, wave, time
from urllib.parse import urlparse
sys.path.insert(0,str(Path(__file__).resolve().parent))
import align
from sound import STYLES,make_bed,mix_graph
from motion import MOTIONS

def ffmpeg():
    exe=shutil.which('ffmpeg')
    if exe:return exe
    import imageio_ffmpeg
    return imageio_ffmpeg.get_ffmpeg_exe()

def run(*args):
    result=subprocess.run([ffmpeg(),'-nostdin','-v','error',*map(str,args)],capture_output=True)
    if result.returncode:
        raise ValueError(result.stderr.decode(errors='replace')[-800:] or 'Media decoding failed')
    return result.stdout

def require(cond,msg):
    if not cond:raise ValueError(msg)

def local(root,rel):
    require(isinstance(rel,str) and rel and ':' not in rel and not rel.startswith(('/','\\')),'Use a relative project file')
    f=(root/rel).resolve()
    require(f.is_relative_to(root) and f.is_file(),f'Missing or out-of-project file: {rel}')
    return f

def clean(s,limit):
    return isinstance(s,str) and 0<len(s.strip())<=limit and s.isprintable()

def read_plan(path,draft=False,needs_voice=True):
    p=json.loads(path.read_text(encoding='utf-8-sig'))
    require(p['format'] in ('short','film'),'format must be short or film')
    require(clean(p['series'],42) and clean(p['title'],110),'Invalid series/title')
    require(isinstance(p['scenes'],list) and 1<=len(p['scenes'])<=200,'Expected 1 to 200 scenes')
    require(isinstance(p['sources'],dict),'Expected a sources object')
    snd=p.get('sound',{})
    require(isinstance(snd,dict),'sound must be an object')
    bed=snd.get('bed','none')
    if isinstance(bed,dict):
        require(set(bed)<= {'file','source'} and bed.get('source') in p['sources'],'A bed file needs a source key whose credit states its licence')
        if needs_voice:local(path.parent,bed['file'])
    else:require(bed in STYLES,'bed must be one of '+', '.join(STYLES)+' or {"file","source"}')
    require(-40<=snd.get('bed_db',-21)<=-6,'bed_db must be -40 to -6')
    require(-30<=snd.get('clip_db',-9)<=0,'clip_db must be -30 to 0')
    for key,s in p['sources'].items():
        require(clean(s['label'],52) and clean(s['credit'],1200),f'Invalid credit {key}')
        require(s['url']=='original' or (urlparse(s['url']).scheme=='https' and urlparse(s['url']).hostname),'Expected https or original')
    for i,r in enumerate(p['scenes'],1):
        k=r['kind']
        require(k in ('switch','reverse','brake','compare','bars','timeline','choice','photo','clip','diagram'),f'Unsupported shot {i}: {k}')
        require(clean(r['line'],410) and clean(r['label'],32),f'Scene {i}: review narration or label length')
        require(r['source'] in p['sources'],f'Missing source on scene {i}')
        if needs_voice:
            if r.get('audio'):local(path.parent,r['audio'])
            elif not draft:raise ValueError(f'Scene {i} has no audio. Record a take or explicitly select --silent-draft.')
        if k in ('clip','photo'):
            require(r['provenance'] in ('archive','original','reconstruction','AI reconstruction','document'),f'Label the media in scene {i}')
            require(r.get('fit','contain') in ('contain','cover'),'Unknown fit')
            c=r.get('center',[.5,.5])
            require(len(c)==2 and all(0<=x<=1 for x in c),'Bad crop center')
            files=r.get('files') if k=='photo' and 'files' in r else [r['file']]
            require(isinstance(files,list) and 1<=len(files)<=6,'Use 1–6 files in a photo scene')
            for f in files:local(path.parent,f)
            if k=='photo':
                require(r.get('motion','push') in MOTIONS,'motion must be one of '+', '.join(MOTIONS))
                require(1<=r.get('zoom',1.08)<=1.4,'zoom must be 1.0–1.4')
            if k=='clip':
                require(r.get('clip_audio','keep') in ('keep','mute'),'clip_audio must be keep or mute')
                require(-30<=r.get('clip_db',0)<=6,'Scene clip_db must be -30 to 6')
        if k=='diagram':
            require(1<=len(r['items'])<=36,'Use 1–36 items')
            for item in r['items']:
                require(item['shape'] in ('circle','box','label','arrow') and item['color'] in ('water','focus','alert','metal','paper'),'Bad diagram object')
                if item['shape']=='label':require(clean(item['text'],30),'Short label required')
                require(len(item['size'])==2 and all(math.isfinite(x) and abs(x)<=1000 for x in item['size']),'Bad object size')
                if item['shape']!='arrow':require(min(item['size'])>0,'Positive sizes required')
                keys=item['keys']
                require(1<=len(keys)<=100 and all(len(pt)==3 and 0<=pt[0]<=1 and 0<=pt[1]<=1000 and 0<=pt[2]<=480 for pt in keys),'Use [fraction,x,y] on 1000x480 stage')
                require(all(b[0]>a[0] for a,b in zip(keys,keys[1:])),'Times must increase')
        if k=='choice':require(len(r['options'])==2 and all(clean(o,20) for o in r['options']),'Two short options required')
        if k=='brake':require(r.get('stage','show') in ('ask','show','explain'),'Invalid cart stage')
        if k=='timeline':require(2<=len(r['events'])<=4 and all(len(e)==2 and all(clean(x,14) for x in e) for e in r['events']),'Use 2–4 pairs of short events')
        if k=='bars':
            v=r['values']
            require(len(v)==len(r['names']) and 2<=len(v)<=4 and all(clean(n,16) for n in r['names']) and all(math.isfinite(a) and a>=0 for a in v) and max(v)>0,'Invalid comparison')
    return p

RATE=24000
def clip_audio(path,seconds):
    """The clip's own sound as mono 24 kHz PCM, or nothing when the file has no audio track."""
    try:return run('-protocol_whitelist','file,pipe','-i',path,'-t',f'{seconds:.3f}','-vn','-ar',RATE,'-ac','1','-f','s16le','-')
    except ValueError:return b''

def prepare(plan,folder,draft,fps):
    samples=bytearray()
    ambient=bytearray()
    cues=[]
    warnings=[]
    count=0
    methods=set()
    for i,row in enumerate(plan['scenes'],1):
        line=row['line']
        if row.get('audio'):
            a=run('-protocol_whitelist','file,pipe','-i',local(folder,row['audio']),'-t','90','-vn','-ar',RATE,'-ac','1','-f','s16le','-')
            require(.25<len(a)/(RATE*2)<90,f'Bad audio duration on scene {i}')
            if max(map(abs,memoryview(a).cast('h')))<80:raise ValueError(f'Empty take {i}')
        else:
            require(draft,'Missing voice')
            a=bytes(int(max(2,len(line.split())/2.6)*RATE)*2)
            warnings.append(f'Scene {i}: silent timing placeholder')
        audio_d=len(a)/(2*RATE)
        frames=math.ceil((audio_d+(5 if row['kind']=='choice' else .32))*fps)
        row['_start']=count/fps
        row['_duration']=frames/fps
        row['_frames']=frames
        count+=frames
        if row['kind']=='clip' and row.get('clip_audio','keep')=='keep':
            sound=clip_audio(local(folder,row['file']),row['_duration'])
            if sound:
                gain=10**(row.get('clip_db',0)/20)
                if gain!=1:
                    from array import array
                    pcm=array('h');pcm.frombytes(sound)
                    sound=array('h',(max(-32768,min(32767,int(x*gain))) for x in pcm)).tobytes()
                row['_clip_audio']=True
        else:sound=b''
        ambient.extend(bytes(2*round(row['_start']*RATE)-len(ambient)))
        ambient.extend(sound[:2*round(row['_duration']*RATE)])
        samples.extend(a)
        samples.extend(bytes(2*round(count*RATE/fps)-len(samples)))
        timed,method=align.cues(align.chunk(line,25 if plan['format']=='short' else 44),a,RATE,audio_d)
        methods.add(method);row['_captions']=method
        row['_cues']=[]
        for a0,b,chunk in timed:
            now,end=row['_start']+a0,row['_start']+b
            cues.append((now,end,chunk));row['_cues'].append((a0,b,chunk))
    ambient.extend(bytes(max(0,len(samples)-len(ambient))))
    plan['_captions']='speech' if methods=={'speech'} else 'estimated' if methods=={'estimated'} else 'mixed'
    plan['_ambient']=bytes(ambient[:len(samples)])
    return samples,cues,warnings,count

def stamp(n):
    t=round(1000*n)
    return f'{t//3600000:02}:{t//60000%60:02}:{t//1000%60:02},{t%1000:03}'

def clip_stream(path,w,h,fps,frames):
    return subprocess.Popen([ffmpeg(),'-nostdin','-v','error','-protocol_whitelist','file,pipe','-i',str(path),'-an',
        '-vf',f'fps={fps},scale={w}:{h}:force_original_aspect_ratio=decrease','-frames:v',str(frames),
        '-f','image2pipe','-c:v','ppm','-'],stdout=subprocess.PIPE)

def read_image(stream):
    from PIL import Image
    line=stream.stdout.readline()
    require(line.strip()==b'P6','Clip too short or unreadable. Supply the full scene including its pause.')
    w,h=map(int,stream.stdout.readline().split())
    require(stream.stdout.readline().strip()==b'255','Unexpected pixel depth')
    return Image.frombytes('RGB',(w,h),stream.stdout.read(w*h*3))

def review(path):
    # Always decode the finished file. No dependency on ffprobe.
    proc=subprocess.run([ffmpeg(),'-hide_banner','-nostats','-xerror','-i',str(path.resolve()),'-map','0:v:0','-map','0:a:0',
        '-vf','scale=256:-2,blackdetect=d=0.4:pix_th=0.07,freezedetect=n=0.0005:d=2',
        '-af','ebur128=peak=true:framelog=quiet','-f','null','-'],capture_output=True,text=True,errors='replace')
    s=proc.stderr
    require(proc.returncode==0,'Decode failed or missing stream: '+s[-440:])
    def num(key):
        match=re.findall(key+r':\s*(-?[\d.]+)',s)
        return float(match[-1]) if match else None
    dims=re.search(r'Video:.+?(\d{2,5})x(\d{2,5})(?=[ ,\[])',s)
    lufs,peak=num(r'\bI'),num('Peak')
    notes=[]
    black=re.findall(r'black_start:([\d.]+)',s)
    still=re.findall(r'freeze_start: ([\d.]+)',s)
    if black:notes.append('Review black intervals')
    if still:notes.append('Check intentional holds')
    if peak is None or peak>-.8:notes.append('Check true peak')
    if lufs is None or not -16<=lufs<=-12:notes.append('Check integrated loudness')
    if not dims:notes.append('Resolution not measured')
    return dict(decode='PASS',size=list(map(int,dims.groups())) if dims else None,lufs=lufs,peak_dbtp=peak,
        black_starts=black,still_starts=still,warnings=notes,publication='HUMAN REVIEW REQUIRED',
        unchecked=['facts','rights','pronunciation','word sync','visual legibility','disclosure','upload settings'])

def caption_checks(cues,seconds):
    """Reading speed, flashes, gaps and overlaps in the caption file, with the time of each problem."""
    notes=[]
    for i,(a,b,text) in enumerate(cues):
        span=b-a
        if span<.7:notes.append(f'{a:.1f}s: caption on screen under 0.7 s ({text!r})')
        elif len(text)/span>21:notes.append(f'{a:.1f}s: {len(text)/span:.0f} characters a second is fast to read')
        if i and a<cues[i-1][1]-.001:notes.append(f'{a:.1f}s: caption overlaps the one before')
        if b>seconds+.05:notes.append(f'{a:.1f}s: caption runs past the end')
    return notes

def render(path,out,draft=False,preview=False):
    from PIL import Image
    from motion import draw
    p=read_plan(path,draft)
    w,h=(640,360) if preview else (1920,1080)
    if p['format']=='short':w,h=h,w
    fps=12 if preview else 24
    a,cues,notes,frames=prepare(p,path.parent,draft,fps)
    snd=p.get('sound',{});bed=snd.get('bed','none')
    if p['format']=='short' and frames/fps>180:notes.append('Long vertical cut. Recheck target platform limits.')
    out.mkdir(parents=True,exist_ok=False)
    target=out/'review.mp4'
    grid=Image.new('RGB',(720,((len(p['scenes'])+2)//3)*135) if w>h else (540,((len(p['scenes'])+2)//3)*320))
    with tempfile.TemporaryDirectory(dir=out) as tmp:
        tmp=Path(tmp)
        for name,pcm in (('voice',a),('clips',p['_ambient'])):
            with wave.open(str(tmp/(name+'.wav')),'wb') as wav:
                wav.setparams((1,2,RATE,0,'NONE','NONE'));wav.writeframes(pcm)
        has_bed=bed!='none'
        if has_bed:
            seed=sum(map(ord,p['title']))%997
            make_bed(run,None if isinstance(bed,dict) else bed,frames/fps,tmp/'bed.wav',seed,
                     local(path.parent,bed['file']) if isinstance(bed,dict) else None)
        enc=subprocess.Popen([ffmpeg(),'-v','error','-y','-f','rawvideo','-pix_fmt','rgb24','-s',f'{w}x{h}','-r',str(fps),'-i','-',
            '-i',str(tmp/'voice.wav'),'-i',str(tmp/'clips.wav'),*(['-i',str(tmp/'bed.wav')] if has_bed else []),
            '-filter_complex',mix_graph(snd.get('bed_db',-21),snd.get('clip_db',-9),has_bed,has_bed or any(a) or any(p['_ambient'])),'-map','0:v','-map','[mix]',
            '-c:v','libx264','-crf','18','-preset','veryfast','-pix_fmt','yuv420p',
            '-c:a','aac','-b:a','160k','-movflags','+faststart',str(tmp/'film.mp4')],stdin=subprocess.PIPE)
        try:
            for i,row in enumerate(p['scenes']):
                clip=media=stills=None
                if row['kind']=='photo':
                    from PIL import ImageOps
                    from motion import Stills
                    images=[]
                    for f in row.get('files') or [row['file']]:
                        with Image.open(local(path.parent,f)) as original:
                            image=ImageOps.exif_transpose(original).convert('RGB')
                            if 'excerpt' in row:
                                x,y,r,b=row['excerpt']
                                require(row['provenance']=='document' and 0<=x<r<=image.width and 0<=y<b<=image.height,
                                        'Document excerpt outside image')
                                image=image.crop((x,y,r,b))
                            images.append(image)
                    stills=Stills(images,(w,h),row.get('fit','contain'),row.get('motion','push'),row.get('zoom',1.08),
                                  tuple(row.get('center',[.5,.5])),row['_duration'],h>w)
                if row['kind']=='clip':clip=clip_stream(local(path.parent,row['file']),w,h,fps,row['_frames'])
                try:
                    for j in range(row['_frames']):
                        t=j/fps
                        if clip:media=read_image(clip)
                        if stills:media=stills.frame(t)
                        cap=next((c for a0,b,c in row['_cues'] if a0<=t<b),'')
                        frame=draw(p,row,(w,h),t,cap if p['format']=='short' or p.get('burn',False) or draft else '',media)
                        if j==row['_frames']//2:
                            thumb=frame.resize((240,135) if w>h else (180,320))
                            grid.paste(thumb,(i%3*thumb.width,i//3*thumb.height))
                        enc.stdin.write(frame.tobytes())
                    if clip:require(clip.wait()==0,'Clip decode failed')
                finally:
                    if clip:
                        clip.stdout.close()
                        if clip.poll() is None:clip.kill();clip.wait()
        finally:
            enc.stdin.close()
            code=enc.wait()
        require(code==0,'Video encoding failed')
        check=review(tmp/'film.mp4')
        require(check['size']==[w,h],'Unexpected encoded dimensions')
        check.update(seconds=round(frames/fps,3),fps=fps,draft=draft,preview=preview,captions=p['_captions'],
                     sound={'bed':bed if not isinstance(bed,dict) else 'file: '+bed['file'],
                            'clip_audio_scenes':sum(1 for r in p['scenes'] if r.get('_clip_audio'))})
        check['warnings']+=notes+caption_checks(cues,frames/fps)
        if p['_captions']!='speech':check['unchecked'].append('caption timing was estimated for scenes without a voice')
        else:check['unchecked']=[x if x!='word sync' else 'word-level sync (captions follow the voice, not word recognition)' for x in check['unchecked']]
        (tmp/'film.mp4').replace(target)
    grid.save(out/'boards.jpg',quality=93)
    (out/'captions.srt').write_text(''.join(f'{i}\n{stamp(a)} --> {stamp(b)}\n{s}\n\n' for i,(a,b,s) in enumerate(cues,1)),encoding='utf8')
    (out/'sources.txt').write_text(p['title']+'\n\n'+'\n\n'.join(f"{s['label']}\n{s['credit']}\n{s['url']}" for s in p['sources'].values()),encoding='utf8')
    p.pop('_ambient',None)
    for name,info in [('timeline',p),('qa',check)]:
        (out/(name+'.json')).write_text(json.dumps(info,indent=2,ensure_ascii=False),encoding='utf8')
    return check

def main():
    parser=argparse.ArgumentParser(description='Local Fatal Flaws Studio renderer')
    sub=parser.add_subparsers(dest='cmd',required=True)
    sub.add_parser('doctor')
    for cmd in ('render','validate','audit','copy-demo'):
        c=sub.add_parser(cmd);c.add_argument('path',type=Path)
        if cmd=='render':
            c.add_argument('out',type=Path)
            c.add_argument('--preview',action='store_true')
        if cmd in ('render','validate'):c.add_argument('--silent-draft',action='store_true')
    args=parser.parse_args()
    if args.cmd=='doctor':
        import PIL,motion
        for heavy in [True,False]:motion.font(24,heavy)
        require(b'libx264' in run('-encoders'),'FFmpeg needs libx264')
        filters=run('-filters')
        for f in [b'loudnorm',b'ebur128',b'blackdetect',b'freezedetect']:require(f in filters,'Missing filter '+f.decode())
        print('Ready',sys.version.split()[0],PIL.__version__,run('-version').splitlines()[0].decode())
        return
    path=args.path.resolve()
    if args.cmd=='copy-demo':
        shutil.copytree(Path(__file__).resolve().parents[1]/'examples',path)
        print(path);return
    if args.cmd=='validate':
        plan=read_plan(path,args.silent_draft)
        _,_,notes,count=prepare(plan,path.parent,args.silent_draft,24)
        info={'seconds':count/24,'warnings':notes}
    elif args.cmd=='audit':info=review(path)
    else:info=render(path,args.out.resolve(),args.silent_draft,args.preview)
    print(json.dumps(info,indent=2))

if __name__=='__main__':
    try:main()
    except (ValueError,OSError,TypeError,KeyError,ImportError) as e:
        print(f'STOP: {e}',file=sys.stderr);sys.exit(2)
