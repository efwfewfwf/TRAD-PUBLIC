import { useEffect, useRef, useState, type PointerEvent } from 'react';
import { Cat, Minus, Pause, Play, Plus, Volume2, VolumeX, X, ZoomIn, ZoomOut } from 'lucide-react';

const clip = new URL('../assets/kitten-dance.webm', import.meta.url).href;
const margin = 8;
const barHeight = 62;
const aspect = 326 / 374;
const clamp = (n: number, limit: number) => Math.max(0, Math.min(n, limit));

export function KittenDance() {
  const launcher = useRef<HTMLButtonElement>(null);
  const video = useRef<HTMLVideoElement>(null);
  const panel = useRef<HTMLDivElement>(null);
  const drag = useRef<{ id: number; x: number; y: number } | null>(null);
  const [open, setOpen] = useState(false);
  const [near, setNear] = useState(false);
  const [playing, setPlaying] = useState(false);
  const [muted, setMuted] = useState(false);
  const [volume, setVolume] = useState(70);
  const [failed, setFailed] = useState(false);
  const [size, setSize] = useState(176);
  const [position, setPosition] = useState({ x: 0, y: 1 });
  const [screen, setScreen] = useState(() => ({ w: window.innerWidth, h: window.innerHeight }));

  useEffect(() => {
    if (!open) return;
    const resize = () => setScreen({ w: window.innerWidth, h: window.innerHeight });
    resize();
    window.addEventListener('resize', resize);
    return () => window.removeEventListener('resize', resize);
  }, [open]);

  // Position is a fraction of the available space so resizing keeps a docked cat in its corner.
  const maxWidth = Math.max(0, Math.min(384, screen.w - margin * 2, (screen.h - 2 * margin - barHeight) * aspect));
  const width = Math.min(size, maxWidth);
  const panelWidth = Math.max(176, width);
  const dx = Math.max(0, screen.w - panelWidth - margin * 2);
  const dy = Math.max(0, screen.h - width / aspect - barHeight - margin * 2);
  const left = margin + dx * position.x;
  const top = margin + dy * position.y;

  // Observe proximity without putting a transparent hit target over the chart.
  useEffect(() => {
    if (!open) return;
    let timer: number | undefined;
    const hide = () => { if (!drag.current) setNear(false); };
    const leave = (e: globalThis.PointerEvent) => {
      // Touchscreens emit pointerleave right after every tap.
      if (e.pointerType !== 'touch') hide();
    };
    if (window.matchMedia('(hover: none)').matches) {
      setNear(true);
      timer = window.setTimeout(hide, 3200);
    }
    const watch = (e: globalThis.PointerEvent) => {
      if (!panel.current || (e.type === 'pointermove' && (drag.current || e.pointerType === 'touch'))) return;
      const pad = 18;
      const box = panel.current.getBoundingClientRect();
      const inside = e.clientX >= box.left - pad && e.clientX <= box.right + pad
        && e.clientY >= box.top - pad && e.clientY <= box.bottom + pad;
      window.clearTimeout(timer);
      setNear(inside);
      if (inside && e.pointerType === 'touch') timer = window.setTimeout(hide, 3200);
    };
    window.addEventListener('pointermove', watch, { passive: true });
    window.addEventListener('pointerup', watch, { passive: true });
    document.addEventListener('pointerleave', leave);
    window.addEventListener('blur', hide);
    return () => {
      window.clearTimeout(timer);
      window.removeEventListener('pointermove', watch);
      window.removeEventListener('pointerup', watch);
      document.removeEventListener('pointerleave', leave);
      window.removeEventListener('blur', hide);
    };
  }, [open]);

  const move = (e: PointerEvent<HTMLVideoElement>) => {
    const start = drag.current;
    if (start?.id !== e.pointerId || !e.buttons) return;
    setPosition({
      x: clamp((e.clientX - start.x - margin) / (dx || 1), 1),
      y: clamp((e.clientY - start.y - margin) / (dy || 1), 1),
    });
  };
  const changeVolume = (delta: number) => {
    const next = clamp((muted ? 0 : volume) + delta, 100);
    if (next > 0) {
      setVolume(next);
      if (video.current) video.current.volume = next / 100;
    }
    setMuted(next === 0);
  };
  const buttonClass = 'grid size-7 place-items-center rounded text-secondary hover:bg-hover hover:text-primary disabled:opacity-40';
  const close = () => {
    video.current?.pause();
    drag.current = null;
    setOpen(false);
    setNear(false);
    setPlaying(false);
    setFailed(false);
    if (document.activeElement?.matches(':focus-visible')) launcher.current?.focus({ preventScroll: true });
  };
  const toggle = () => {
    const player = video.current;
    if (!player) return;
    if (!player.paused) player.pause();
    else void player.play().catch(() => { if (player.isConnected) setFailed(true); });
  };
  const controls = [
    { label: playing ? '暫停' : '繼續播放', Icon: playing ? Pause : Play, action: toggle, disabled: failed },
    { label: '縮小', Icon: ZoomOut, action: () => setSize(Math.max(96, width - 32)), disabled: width <= 96 },
    { label: '放大', Icon: ZoomIn, action: () => setSize(Math.min(maxWidth, width + 32)), disabled: width >= maxWidth },
    { label: '關閉小貓', Icon: X, action: close },
  ];

  return (
    <div onKeyDown={(e) => {
      if (e.code === 'Space' || e.key.startsWith('Arrow')) e.stopPropagation();
      if (open && e.key === 'Escape') close();
    }}>
      <button
        ref={launcher}
        type="button"
        aria-label={open ? '停止三隻小貓' : '播放三隻小貓'}
        aria-expanded={open}
        title={open ? '停止三隻小貓' : '播放三隻小貓（有聲）'}
        onMouseDown={e => e.preventDefault()}
        onClick={open ? close : () => setOpen(true)}
        className={`flex items-center gap-1 rounded px-2 py-2 text-xs ${
          open ? 'bg-accent-soft text-accent' : 'text-secondary hover:bg-hover hover:text-primary'
        }`}
      >
        <Cat className="size-4" />
        三隻小貓
      </button>
      {open && (
        <div ref={panel} role="group" aria-label="三隻小貓"
          className="pointer-events-none fixed z-20 flex select-none flex-col items-center"
          style={{ left, top, width: panelWidth }}
        >
          <video
            ref={video}
            aria-label="三隻小貓跟著音樂跳舞，拖曳或按方向鍵移動"
            title="拖曳小貓移動，或使用方向鍵"
            className="pointer-events-auto block cursor-grab touch-none active:cursor-grabbing"
            style={{ width, aspectRatio: aspect }}
            tabIndex={0} draggable={false}
            onLoadedMetadata={e => { e.currentTarget.volume = volume / 100; }}
            onPointerDown={e => {
              if (!e.isPrimary || e.button !== 0) return;
              e.currentTarget.setPointerCapture(e.pointerId);
              drag.current = { id: e.pointerId, x: e.clientX - left, y: e.clientY - top };
            }}
            onPointerMove={move}
            onLostPointerCapture={() => { drag.current = null; }}
            onKeyDown={e => {
              if (!e.key.startsWith('Arrow')) return;
              e.preventDefault();
              const x = Number(e.key === 'ArrowRight') - Number(e.key === 'ArrowLeft');
              const y = Number(e.key === 'ArrowDown') - Number(e.key === 'ArrowUp');
              setPosition({ x: clamp(position.x + 24 * x / (dx || 1), 1), y: clamp(position.y + 24 * y / (dy || 1), 1) });
            }}
            src={clip} autoPlay loop playsInline muted={muted} disablePictureInPicture
            onPlaying={() => setPlaying(true)}
            onPause={() => setPlaying(false)}
            onError={() => setFailed(true)}
          />
          {failed && <span role="alert" className="absolute top-1 rounded bg-surface p-2 text-xs">無法播放，請關閉後重試</span>}
          <div role="toolbar" aria-label="小貓控制"
            onMouseDown={e => e.preventDefault()}
            className={`flex flex-col rounded-lg border border-strong bg-surface p-0.5 motion-safe:transition-opacity duration-100 has-[:focus-visible]:opacity-100 has-[:focus-visible]:pointer-events-auto ${
              near || failed ? 'pointer-events-auto opacity-100' : 'pointer-events-none opacity-0'
            }`}
          >
            <div className="flex justify-between">
              {controls.map(({ label, Icon, action, disabled }, index) => (
                <button key={index} type="button" title={label} aria-label={label}
                  onClick={action} disabled={disabled} className={buttonClass}>
                  <Icon className="size-4" />
                </button>
              ))}
            </div>
            <div className="flex items-center">
              <button type="button" className={buttonClass} onClick={() => setMuted(!muted)}
                title={muted ? '開啟聲音' : '靜音'} aria-label={muted ? '開啟聲音' : '靜音'}>
                {muted ? <VolumeX className="size-4" /> : <Volume2 className="size-4" />}
              </button>
              <button type="button" className={buttonClass} title="降低音量" aria-label="降低音量"
                onClick={() => changeVolume(-10)} disabled={muted}>
                <Minus className="size-4" />
              </button>
              <output className="w-10 text-center text-xs tabular-nums" aria-label="音量">{muted ? 0 : volume}%</output>
              <button type="button" className={buttonClass} title="提高音量" aria-label="提高音量"
                onClick={() => changeVolume(10)} disabled={!muted && volume === 100}>
                <Plus className="size-4" />
              </button>
            </div>
          </div>
        </div>
      )}
    </div>
  );
}
