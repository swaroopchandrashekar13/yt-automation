import unittest, tempfile, sys, json, os, shutil
from pathlib import Path
ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT/'scripts'))
from studio import read_plan,render,review,run,local,prepare
from cover import cover
from PIL import Image
import align, sound
from motion import Stills

class Checks(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory(prefix='studio checks ')
        self.p=Path(self.tmp.name).resolve()
        self.path=self.p/'case.json'
        self.data=json.loads((ROOT/'examples/part1.json').read_text())
        shutil.copyfile(ROOT/'examples/audio/1-1.wav',self.p/'line.wav')
        self.r=self.data['scenes'][0];self.r['audio']='line.wav'
        self.data['scenes']=[self.r]
    def tearDown(self):self.tmp.cleanup()
    def write(self):
        self.path.write_text(json.dumps(self.data),encoding='utf8')
        return self.path
    def test_examples(self):
        for name in ('part1','part2','part3','film'):
            p=read_plan(ROOT/f'examples/{name}.json')
            self.assertGreater(len(p['scenes']),2)
    def test_absent_take(self):
        del self.r['audio']
        with self.assertRaises(ValueError):read_plan(self.write())
        self.assertTrue(read_plan(self.write(),True))
    def test_unknown_source(self):
        self.r['source']='invented'
        with self.assertRaises(ValueError):read_plan(self.write())
    def test_traversal(self):
        with self.assertRaises(ValueError):local(self.p,'../'+self.p.name+'-other/t.wav')
        with self.assertRaises(ValueError):local(self.p,str(self.p/'line.wav'))
    def test_invalid_plan(self):
        for kind in ('unknown','bars'):
            self.r.update(kind=kind,names=['A','B'],values=[0,0])
            with self.assertRaises(ValueError):read_plan(self.write())
    def test_badvideo(self):
        with self.assertRaises(ValueError):review(self.p/'line.wav')
    def test_too_short(self):
        run('-f','lavfi','-i','color=red:size=320x180:duration=0.4','-c:v','libx264',self.p/'tiny.mp4')
        self.r.update(kind='clip',file='tiny.mp4',provenance='original')
        with self.assertRaises(ValueError):render(self.write(),self.p/'bad',preview=True)
        self.assertFalse((self.p/'bad/review.mp4').exists())
    def test_real_media_and_charts(self):
        run('-f','lavfi','-i','testsrc2=size=320x180:duration=5','-c:v','libx264',self.p/'a.mp4')
        jpg=self.p/'still.jpg'
        Image.new('RGB',(400,230),'#a74711').save(jpg)
        cover(jpg,self.p/'cover','WHAT MOVED','right','original test')
        with Image.open(self.p/'cover/thumbnail.jpg') as im:self.assertEqual(im.size,(1280,720))
        self.data['format']='film'
        self.data['scenes']=[{**self.r,**extra} for extra in [
            dict(kind='clip',file='a.mp4',provenance='AI reconstruction'),
            dict(kind='photo',file='still.jpg',provenance='original',fit='cover'),
            dict(kind='choice',options=['A','B']),dict(kind='timeline',events=[['1','test'],['2','stop']]),
            dict(kind='bars',names=['A','B'],values=[1,2]),
            dict(kind='diagram',items=[dict(shape='circle',size=[70,70],keys=[[0,110,200],[1,880,200]],color='water')])]]
        q=render(self.write(),self.p/'result',preview=True)
        self.assertEqual(q['size'],[640,360])
        self.assertEqual(q['decode'],'PASS')
        with self.assertRaises(FileExistsError):render(self.path,self.p/'result',preview=True)
    def test_unlabelled_clip(self):
        self.r.update(kind='clip',file='line.wav',provenance='mystery')
        with self.assertRaises(ValueError):read_plan(self.write())
    def test_bad_keys(self):
        self.r.update(kind='diagram',items=[dict(shape='circle',size=[70,70],keys=[[1,110,200],[0,880,200]],color='water')])
        with self.assertRaises(ValueError):read_plan(self.write())

class Version11(unittest.TestCase):
    """Sound bed, kept clip sound, captions that follow the voice, and moving stills."""
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory(prefix='studio 1.1 ')
        self.p=Path(self.tmp.name).resolve()
        shutil.copyfile(ROOT/'examples/audio/1-1.wav',self.p/'line.wav')
    def tearDown(self):self.tmp.cleanup()
    def plan(self,scenes,**extra):
        data={'format':'film','series':'Test','title':'Version check','sources':{'o':{'label':'Original','url':'original','credit':'Made for this test'}},
              'scenes':scenes,**extra}
        path=self.p/'plan.json';path.write_text(json.dumps(data),encoding='utf8');return path
    def pcm(self,*args):
        return run(*args,'-ar',24000,'-ac','1','-f','s16le','-')

    def test_captions_follow_the_voice(self):
        # 0.5 s quiet, a 1 s "sentence", a 0.4 s breath, another 1 s, then quiet
        a=self.pcm('-f','lavfi','-i','aevalsrc=0.5*sin(2*PI*220*t)*between(t\\,0.5\\,1.5)+0.5*sin(2*PI*220*t)*between(t\\,1.9\\,2.9):s=24000:d=3.3')
        regions=align.speech_regions(a,24000)
        self.assertEqual(len(regions),2)
        self.assertAlmostEqual(regions[0][0],.5,delta=.05);self.assertAlmostEqual(regions[1][0],1.9,delta=.05)
        chunks=align.chunk('The slope moved first. Then the water rose fast.',44)
        self.assertEqual(chunks,['The slope moved first.','Then the water rose fast.'])
        cues,method=align.cues(chunks,a,24000,3.3)
        self.assertEqual(method,'speech')
        self.assertAlmostEqual(cues[0][0],.44,delta=.08)  # appears with the voice, not at 0
        self.assertTrue(1.45<=cues[0][1]<=1.8)  # ends in the breath
        self.assertAlmostEqual(cues[1][0],1.84,delta=.08)  # the second starts when the voice does
        self.assertLessEqual(cues[1][1],3.2)
        silent,method=align.cues(chunks,bytes(24000*2),24000,1.0)
        self.assertEqual(method,'estimated')

    def test_every_bed_style_is_audible(self):
        for style in sound.STYLES[1:]:
            sound.make_bed(run,style,4,self.p/f'{style}.wav',seed=3)
            level=review_audio(self.p/f'{style}.wav')
            self.assertGreater(level,-60,style)

    def test_clip_sound_is_kept_and_can_be_muted(self):
        run('-f','lavfi','-i','testsrc2=size=320x180:duration=4','-f','lavfi','-i','sine=f=440:d=4','-shortest',
            '-c:v','libx264','-c:a','aac',self.p/'noisy.mp4')
        scene=dict(kind='clip',file='noisy.mp4',provenance='archive',label='Clip',line='One two three four five six.',source='o')
        kept=render(self.plan([scene]),self.p/'kept',draft=True,preview=True)
        self.assertEqual(kept['sound']['clip_audio_scenes'],1)
        self.assertGreater(kept['lufs'],-30)  # the clip's tone is in the mix
        muted=render(self.plan([{**scene,'clip_audio':'mute'}]),self.p/'muted',draft=True,preview=True)
        self.assertEqual(muted['sound']['clip_audio_scenes'],0)
        self.assertTrue(muted['lufs'] is None or muted['lufs']<-50)

    def test_bed_under_the_voice(self):
        run('-i',self.p/'line.wav','-af','adelay=600','-y',self.p/'late.wav')  # the voice starts 0.6 s in
        scene=dict(kind='timeline',events=[['1','a'],['2','b']],label='Bed',line='A short line.',source='o',audio='late.wav')
        q=render(self.plan([scene],sound={'bed':'pulse','bed_db':-20}),self.p/'bed',preview=True)
        self.assertEqual(q['sound']['bed'],'pulse')
        self.assertEqual(q['captions'],'speech')
        self.assertTrue(-16<=q['lufs']<=-12)
        cues=(self.p/'bed/captions.srt').read_text()
        self.assertIn('00:00:00,5',cues)  # the first caption waits for the voice (0.6 s, shown 0.06 s early)

    def test_bed_file_needs_a_licensed_source(self):
        sound.make_bed(run,'room',3,self.p/'room.wav')
        scene=dict(kind='timeline',events=[['1','a'],['2','b']],label='Bed',line='A line.',source='o',audio='line.wav')
        with self.assertRaises(ValueError):read_plan(self.plan([scene],sound={'bed':{'file':'room.wav'}}))
        with self.assertRaises(ValueError):read_plan(self.plan([scene],sound={'bed':'orchestra'}))
        self.assertTrue(read_plan(self.plan([scene],sound={'bed':{'file':'room.wav','source':'o'}})))

    def test_stills_move_smoothly(self):
        im=Image.radial_gradient('L').convert('RGB').resize((900,600))
        for motion in ('push','pull','pan-left','tilt-up'):
            s=Stills([im],(320,180),'cover',motion,1.2,(.5,.5),3,False)
            a,b,c=s.frame(0),s.frame(1.5),s.frame(3)
            self.assertEqual(a.size,(320,180))
            self.assertNotEqual(a.tobytes(),c.tobytes(),motion)
            self.assertNotEqual(a.tobytes(),b.tobytes(),motion)
        still=Stills([im],(320,180),'cover','none',1.2,(.5,.5),3,False)
        self.assertEqual(still.frame(0).tobytes(),still.frame(3).tobytes())

    def test_photo_sequence_renders(self):
        for i,col in enumerate(('#a74711','#1c4f7a','#d8c9a0')):Image.new('RGB',(800,500),col).save(self.p/f'p{i}.jpg')
        scene=dict(kind='photo',files=['p0.jpg','p1.jpg','p2.jpg'],provenance='archive',fit='cover',motion='pan-right',zoom=1.15,
                   label='Archive',line='Three photographs.',source='o',audio='line.wav')
        q=render(self.plan([scene]),self.p/'photos',preview=True)
        self.assertEqual(q['decode'],'PASS')
        with self.assertRaises(ValueError):read_plan(self.plan([{**scene,'motion':'spin'}]))
        with self.assertRaises(ValueError):read_plan(self.plan([{**scene,'files':[]}]))

    def test_caption_checks(self):
        notes=' '.join(__import__('studio').caption_checks([(0,.4,'Hi'),(.3,1.0,'x'*40),(1.0,9,'end')],5))
        for word in ('under 0.7','overlaps','fast to read','past the end'):self.assertIn(word,notes)

def review_audio(path):
    import re,subprocess
    from studio import ffmpeg
    s=subprocess.run([ffmpeg(),'-hide_banner','-nostats','-i',str(path),'-af','ebur128','-f','null','-'],capture_output=True,text=True).stderr
    found=re.findall(r'\bI:\s*(-?[\d.]+)',s)
    return float(found[-1]) if found else -120

if __name__=='__main__':unittest.main()
