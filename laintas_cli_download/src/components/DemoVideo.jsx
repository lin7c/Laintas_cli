import { useEffect, useRef, useState } from 'react';
import { Pause, Play, RotateCcw } from 'lucide-react';
import { useMotionPreference } from '../hooks/useMotionPreference';
import { useLanguage } from '../contexts/LanguageContext';

/* Visibility may pause playback; only the visitor can undo a manual pause. */
export default function DemoVideo({ lang, c }) {
  const { t: lt } = useLanguage();
  const u = lt.ui;
  const ref = useRef(null);
  const visible = useRef(false);
  const wantsPlayback = useRef(true);
  const automaticPause = useRef(false);
  const [playing, setPlaying] = useState(false);
  const [failed, setFailed] = useState(false);
  const reducedMotion = useMotionPreference();
  const variant = lang === 'zh' ? 'zh' : 'en';

  useEffect(() => {
    const video = ref.current;
    if (!video) return;
    wantsPlayback.current = !reducedMotion;
    automaticPause.current = false;
    setFailed(false);
    setPlaying(false);
    const pause = () => {
      if (!video.paused) { automaticPause.current = true; video.pause(); }
    };
    const update = () => {
      if (visible.current && !document.hidden && wantsPlayback.current) video.play().catch(() => {});
      else pause();
    };
    const observer = new IntersectionObserver(([entry]) => {
      visible.current = entry.isIntersecting;
      update();
    }, { threshold: 0.2 });
    observer.observe(video);
    document.addEventListener('visibilitychange', update);
    return () => { observer.disconnect(); document.removeEventListener('visibilitychange', update); pause(); };
  }, [variant, reducedMotion]);

  function toggle() {
    const video = ref.current;
    if (!video) return;
    if (video.paused) {
      wantsPlayback.current = true;
      video.play().catch(() => setFailed(true));
    } else {
      wantsPlayback.current = false;
      video.pause();
    }
  }
  function restart() {
    const video = ref.current;
    if (!video) return;
    if (failed) video.load();
    setFailed(false);
    video.currentTime = 0;
    wantsPlayback.current = true;
    video.play().catch(() => setFailed(true));
  }
  return <figure id="demo" className="hp-video">
    <div className="hp-video-toolbar">
      <div><button type="button" onClick={toggle} aria-label={playing ? u.pauseDemo : u.playDemo} aria-pressed={playing}>
        {playing ? <Pause size={15} aria-hidden="true" /> : <Play size={15} aria-hidden="true" />}<span>{playing ? u.pause : u.play}</span>
      </button><button type="button" onClick={restart} aria-label={u.restartDemo}><RotateCcw size={15} aria-hidden="true" /><span>{u.restart}</span></button></div>
    </div>
    <div className="hp-video-frame">
      <video ref={ref} key={variant} muted loop playsInline preload="metadata" controls
        onPlay={() => { wantsPlayback.current = true; setPlaying(true); }}
        onPause={() => {
          setPlaying(false);
          if (automaticPause.current) automaticPause.current = false;
          else wantsPlayback.current = false;
        }}
        onError={() => setFailed(true)}
        poster={`/media/laintas-cli-demo-${variant}.jpg`} aria-label={u.demoDemo}>
        <source src={`/media/laintas-cli-demo-${variant}.webm`} type="video/webm" />
        <source src={`/media/laintas-cli-demo-${variant}.mp4`} type="video/mp4" />
      </video>
    </div>
    {failed && <p className="demo-error" role="status">{u.demoFailed}
      <a href={`/media/laintas-cli-demo-${variant}.mp4`}>{u.openVideo}</a>
      <button type="button" onClick={restart}>{u.tryAgain}</button>
    </p>}
  </figure>;
}
