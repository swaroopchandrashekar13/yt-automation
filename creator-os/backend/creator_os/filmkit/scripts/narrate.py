"""Optional local narration. Accept user-supplied Kokoro v1.0 model files. No downloading."""
import argparse,hashlib,json,os
from pathlib import Path
from studio import read_plan, local, require

def sha(p):
    with p.open('rb') as f:return hashlib.file_digest(f,'sha256').hexdigest()

def main():
    ap=argparse.ArgumentParser()
    ap.add_argument('plan',type=Path)
    ap.add_argument('model',type=Path)
    ap.add_argument('voices',type=Path)
    ap.add_argument('--voice',default='af_heart')
    ap.add_argument('--speed',type=float,default=1.)
    args=ap.parse_args()
    require(.7<=args.speed<=1.3,'Speed range 0.7–1.3')
    path=args.plan.resolve()
    plan=read_plan(path,needs_voice=False)
    out=path.with_suffix('.voiced.json')
    require(not out.exists(),'Use a new project filename for a new voice revision')
    import soundfile as sf
    from kokoro_onnx import Kokoro
    engine=Kokoro(str(args.model),str(args.voices))
    version=[args.voice,args.speed,sha(args.model),sha(args.voices)]
    cache=path.parent/'studio-takes'
    require(not cache.is_symlink() and cache.resolve().is_relative_to(path.parent),'Invalid cache directory')
    cache.mkdir(exist_ok=True)
    for i,row in enumerate(plan['scenes'],1):
        if row.get('audio'):
            local(path.parent,row['audio'])
            continue
        text=row.get('pronunciation',row['line'])
        key=hashlib.sha256(json.dumps([version,text]).encode()).hexdigest()
        f=cache/(key+'.wav')
        require(not f.is_symlink(),'Invalid take')
        if not f.exists():
            a,sr=engine.create(text,voice=args.voice,speed=args.speed,lang='en-us')
            tmp=f.with_suffix('.tmp')
            with tmp.open('xb') as stream:sf.write(stream,a,sr,format='WAV')
            tmp.replace(f)
        row['audio']=f.relative_to(path.parent).as_posix()
        print('Prepared',i)
    with out.open('x',encoding='utf8') as f:json.dump(plan,f,indent=2,ensure_ascii=False)
    print(out)
if __name__=='__main__':main()
