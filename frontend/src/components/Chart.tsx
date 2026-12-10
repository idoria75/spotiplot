import { BarChart, HeatmapChart } from "echarts/charts";
import { GridComponent, LegendComponent, TooltipComponent, VisualMapComponent } from "echarts/components";
import * as echarts from "echarts/core";
import { CanvasRenderer } from "echarts/renderers";
import { useEffect, useRef } from "react";
import { useDarkMode } from "../hooks";

echarts.use([BarChart, HeatmapChart, GridComponent, LegendComponent, TooltipComponent, VisualMapComponent, CanvasRenderer]);

export type EChartsOption = echarts.EChartsCoreOption;

/** Chart colors per mode, from the logo and validated (light on #ffffff, dark on #2a2a2a):
 * plays = brand green, skips = blue. Mirrors the CSS variables in styles.css. */
export interface Tokens {
  dark: boolean;
  surface: string;
  text: string;
  textMuted: string;
  grid: string;
  axis: string;
  series: [string, string]; // [plays: green, skips: blue]
  ramp: string[]; // sequential green; the first step is "near zero" and recedes into the surface
}

const LIGHT: Tokens = {
  dark: false,
  surface: "#ffffff",
  text: "#1c1c1c",
  textMuted: "#666666",
  grid: "#e7e7e7",
  axis: "#c2c2c2",
  series: ["#37751f", "#257de0"],
  ramp: ["#f1f6ee", "#d3e8c6", "#aed79a", "#84c06a", "#5ea544", "#3f8a27", "#2c6e17", "#1d4f0e"],
};

const DARK: Tokens = {
  dark: true,
  surface: "#2a2a2a",
  text: "#e8e8e8",
  textMuted: "#a0a0a0",
  grid: "#3a3a3a",
  axis: "#555555",
  series: ["#4a9a2a", "#338ced"],
  ramp: ["#31352e", "#2d5a1d", "#367422", "#4a9a2a", "#6db84b", "#98d27a", "#c4e8ae"],
};

export function useTokens(): Tokens {
  return useDarkMode() ? DARK : LIGHT;
}

export const FONT = 'system-ui, -apple-system, "Segoe UI", sans-serif';

/** Shared look for axis charts: hairline grid, recessive axes, system font. */
export function axisDefaults(t: Tokens) {
  const label = { color: t.textMuted, fontFamily: FONT, fontSize: 11 };
  return {
    textStyle: { fontFamily: FONT, color: t.text },
    category: {
      axisLine: { lineStyle: { color: t.axis } },
      axisTick: { show: false },
      axisLabel: label,
    },
    value: {
      splitLine: { lineStyle: { color: t.grid, width: 1 } },
      axisLine: { show: false },
      axisLabel: label,
    },
    tooltip: {
      confine: true,
      backgroundColor: t.surface,
      borderColor: t.dark ? "rgba(255,255,255,0.10)" : "rgba(11,11,11,0.10)",
      textStyle: { color: t.text, fontFamily: FONT, fontSize: 12 },
      extraCssText: "box-shadow: 0 4px 16px rgba(0,0,0,0.12); border-radius: 8px;",
    },
  };
}

/** Escape text that came from the API before it goes into an HTML tooltip. */
export function esc(s: unknown): string {
  return String(s ?? "").replace(/[&<>"']/g, (c) => `&#${c.charCodeAt(0)};`);
}

interface Props {
  option: EChartsOption;
  height: number;
  /** Accessible name; the table view next to the chart carries the values. */
  label: string;
  dimmed?: boolean;
  /** Called with the data index of a clicked bar/cell. */
  onClick?: (dataIndex: number) => void;
}

export function Chart({ option, height, label, dimmed, onClick }: Props) {
  const ref = useRef<HTMLDivElement>(null);
  const chart = useRef<echarts.ECharts | null>(null);
  // The latest handler, so the click listener is bound once.
  const clickRef = useRef(onClick);
  clickRef.current = onClick;

  useEffect(() => {
    const el = ref.current!;
    const c = echarts.init(el, undefined, { renderer: "canvas" });
    chart.current = c;
    c.on("click", (p) => clickRef.current?.((p as { dataIndex: number }).dataIndex));
    const ro = new ResizeObserver(() => c.resize());
    ro.observe(el);
    return () => {
      ro.disconnect();
      c.dispose();
      chart.current = null;
    };
  }, []);

  useEffect(() => {
    chart.current?.setOption(option, { notMerge: true });
  }, [option]);

  return (
    <div
      ref={ref}
      role="img"
      aria-label={label}
      className="chart"
      style={{ height, opacity: dimmed ? 0.5 : 1 }}
    />
  );
}
