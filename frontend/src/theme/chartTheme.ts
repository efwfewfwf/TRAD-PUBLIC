import { useCallback, useEffect, useMemo, useState } from 'react';

export type ThemeMode = 'dark' | 'light' | 'system';
export type ResolvedTheme = 'dark' | 'light';
export type UpDownMode = 'intl' | 'tw' | 'cb';

export interface ChartPalette {
  background: string;
  surface: string;
  text: string;
  gridHorz: string;
  gridVert: string;
  border: string;
  crosshair: string;
  crosshairLabelBg: string;
  up: string;
  down: string;
  upVolume: string;
  downVolume: string;
  ma7: string;
  ma25: string;
  ma99: string;
  ema20: string;
  ema50: string;
  ema200: string;
  bollUpper: string;
  bollMid: string;
  bollLower: string;
  vwap: string;
  supertrend: string;
  macdDif: string;
  macdDea: string;
  rsi6: string;
  rsi14: string;
  rsi24: string;
  kdjK: string;
  kdjD: string;
  kdjJ: string;
  obv: string;
  atr: string;
  sar: string;
  ichiTenkan: string;
  ichiKijun: string;
  ichiSpanA: string;
  ichiSpanB: string;
  donchian: string;
  stochK: string;
  stochD: string;
  cci: string;
  wr: string;
  adx: string;
  mfi: string;
  keltner: string;
  hma: string;
  roc: string;
  aroonUp: string;
  aroonDown: string;
  bubbleText: string;
  tooltipBg: string;
  drawingLine: string;
  overlays: string[];
  oscillators: string[];
  netEquity: string;
  grossEquity: string;
  benchmarkEquity: string;
  manualMarker: string;
  heatmapLow: string;
  heatmapMid: string;
  heatmapHigh: string;
}

export function resolveChartPalette(theme: ResolvedTheme, upDown: UpDownMode): ChartPalette {
  const isLight = theme === 'light';

  let up = isLight ? '#0a9f6e' : '#0ecb81';
  let down = isLight ? '#d9304a' : '#f6465d';
  let upVolume = isLight ? 'rgba(10, 159, 110, 0.28)' : 'rgba(14, 203, 129, 0.28)';
  let downVolume = isLight ? 'rgba(217, 48, 74, 0.28)' : 'rgba(246, 70, 93, 0.28)';

  if (upDown === 'tw') {
    const tmp = up;
    up = down;
    down = tmp;
    const tmpV = upVolume;
    upVolume = downVolume;
    downVolume = tmpV;
  } else if (upDown === 'cb') {
    up = isLight ? '#0284c7' : '#38bdf8';
    down = isLight ? '#ea580c' : '#fb923c';
    upVolume = isLight ? 'rgba(2, 132, 199, 0.28)' : 'rgba(56, 189, 248, 0.28)';
    downVolume = isLight ? 'rgba(234, 88, 12, 0.28)' : 'rgba(251, 146, 60, 0.28)';
  }

  return {
    background: isLight ? '#fcfcfd' : '#17181b',
    surface: isLight ? '#f4f5f7' : '#1e2024',
    text: isLight ? '#6d727c' : '#8c919b',
    gridHorz: isLight ? '#f0f1f3' : '#1f2125',
    gridVert: 'transparent',
    border: isLight ? '#e6e7eb' : '#2a2c32',
    crosshair: isLight ? '#a3a7b0' : '#6a6f7a',
    crosshairLabelBg: isLight ? '#33363d' : '#3a3d45',
    up,
    down,
    upVolume,
    downVolume,
    ma7: isLight ? '#e08a3c' : '#e9a566',
    ma25: isLight ? '#6f80e0' : '#8f9cf0',
    ma99: isLight ? '#9a9fa9' : '#6d727e',
    ema20: '#fb923c',
    ema50: '#22d3ee',
    ema200: '#c084fc',
    bollUpper: '#60a5fa',
    bollMid: '#f59e0b',
    bollLower: '#60a5fa',
    vwap: '#2dd4bf',
    supertrend: '#a855f7',
    macdDif: isLight ? '#e08a3c' : '#e9a566',
    macdDea: isLight ? '#6f80e0' : '#8f9cf0',
    rsi6: '#f59e0b',
    rsi14: '#a855f7',
    rsi24: '#38bdf8',
    kdjK: '#f59e0b',
    kdjD: '#38bdf8',
    kdjJ: '#e879f9',
    obv: '#14b8a6',
    atr: '#f97316',
    sar: isLight ? '#7c3aed' : '#c084fc',
    ichiTenkan: '#3b82f6',
    ichiKijun: '#ef4444',
    ichiSpanA: up,
    ichiSpanB: down,
    donchian: '#0ea5e9',
    stochK: '#f59e0b',
    stochD: '#38bdf8',
    cci: '#a855f7',
    wr: '#14b8a6',
    adx: '#f59e0b',
    mfi: '#22c55e',
    keltner: '#f472b6',
    hma: isLight ? '#0d9488' : '#2dd4bf',
    roc: '#38bdf8',
    aroonUp: up,
    aroonDown: down,
    bubbleText: '#ffffff',
    tooltipBg: isLight ? 'rgba(255, 255, 255, 0.96)' : 'rgba(18, 22, 28, 0.96)',
    drawingLine: isLight ? '#d97706' : '#f0b90b',
    overlays: ['#38bdf8', '#f59e0b', '#a855f7', '#14b8a6', '#fb7185', '#eab308'],
    oscillators: ['#3b82f6', '#a855f7', '#14b8a6', '#f59e0b'],
    netEquity: up,
    grossEquity: '#f59e0b',
    benchmarkEquity: isLight ? '#64748b' : '#94a3b8',
    manualMarker: '#f59e0b',
    heatmapLow: isLight ? 'rgba(217, 48, 74, 0.20)' : 'rgba(246, 70, 93, 0.25)',
    heatmapMid: isLight ? 'rgba(37, 99, 235, 0.14)' : 'rgba(59, 130, 246, 0.18)',
    heatmapHigh: isLight ? 'rgba(10, 159, 110, 0.24)' : 'rgba(14, 203, 129, 0.30)',
  };
}

function computeResolvedTheme(mode: ThemeMode): ResolvedTheme {
  if (mode === 'system') {
    if (typeof window !== 'undefined' && window.matchMedia('(prefers-color-scheme: light)').matches) {
      return 'light';
    }
    return 'dark';
  }
  return mode;
}

export function useThemeSettings() {
  const [themeMode, setThemeModeState] = useState<ThemeMode>(() => {
    const saved = localStorage.getItem('qs-theme');
    return saved === 'light' || saved === 'system' ? saved : 'dark';
  });
  const [upDownMode, setUpDownModeState] = useState<UpDownMode>(() => {
    const saved = localStorage.getItem('qs-updown');
    return saved === 'tw' || saved === 'cb' ? saved : 'intl';
  });
  const [resolvedTheme, setResolvedTheme] = useState<ResolvedTheme>(() =>
    computeResolvedTheme(
      (localStorage.getItem('qs-theme') as ThemeMode | null) ?? 'dark',
    ),
  );

  const applyDomAttributes = useCallback((mode: ThemeMode, upDown: UpDownMode) => {
    const res = computeResolvedTheme(mode);
    setResolvedTheme(res);
    document.documentElement.setAttribute('data-theme', res);
    document.documentElement.setAttribute('data-updown', upDown);
  }, []);

  useEffect(() => {
    applyDomAttributes(themeMode, upDownMode);
    if (themeMode !== 'system') return;
    const mq = window.matchMedia('(prefers-color-scheme: light)');
    const listener = () => applyDomAttributes('system', upDownMode);
    mq.addEventListener('change', listener);
    return () => mq.removeEventListener('change', listener);
  }, [themeMode, upDownMode, applyDomAttributes]);

  const setThemeMode = useCallback((next: ThemeMode) => {
    localStorage.setItem('qs-theme', next);
    setThemeModeState(next);
  }, []);

  const cycleThemeMode = useCallback(() => {
    setThemeMode(themeMode === 'dark' ? 'light' : themeMode === 'light' ? 'system' : 'dark');
  }, [themeMode, setThemeMode]);

  const setUpDownMode = useCallback((next: UpDownMode) => {
    localStorage.setItem('qs-updown', next);
    setUpDownModeState(next);
  }, []);

  return {
    themeMode,
    resolvedTheme,
    upDownMode,
    setThemeMode,
    cycleThemeMode,
    setUpDownMode,
    // A new palette makes the chart rebuild every series, dropping and re-adding the live bar.
    palette: useMemo(() => resolveChartPalette(resolvedTheme, upDownMode), [resolvedTheme, upDownMode]),
  };
}
