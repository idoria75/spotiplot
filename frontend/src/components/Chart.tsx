import { BarChart, HeatmapChart } from "echarts/charts";
import { GridComponent, LegendComponent, TooltipComponent, VisualMapComponent } from "echarts/components";
import * as echarts from "echarts/core";
import { CanvasRenderer } from "echarts/renderers";
import { useEffect, useRef } from "react";
import { useDarkMode } from "../hooks";

echarts.use([BarChart, HeatmapChart, GridComponent, LegendComponent, TooltipComponent, VisualMapComponent, CanvasRenderer]);

export type EChartsOption = echarts.EChartsCoreOption;

/** Chart colors per mode (validated palette; see the dataviz reference). Mirrors styles.css. */
export interface Tokens {
  dark: boolean;
  surface: string;
  text: string;
  textMuted: string;
  grid: string;
  axis: string;
  series: [string, string]; // slot 1 blue, slot 2 orange
  ramp: string[]; // sequential blue, light -> dark (dark mode: reversed toward the surface)
}

const LIGHT: Tokens = {
  dark: false,
  surface: "#ffffff",
  text: "#191919",
  textMuted: "#666666",
  grid: "#e7e7e7",
  axis: "#c2c2c2",
  series: ["#257de0", "#f47230"],
  ramp: ["#f3f7fc", "#cce3fd", "#9dc8f7", "#6aabf1", "#338ced", "#2370cd", "#1757ac", "#0e3d7e"],
};

const DARK: Tokens = {
  dark: true,
  surface: "#191919",
  text: "#efefef",
  textMuted: "#9c9c9c",
  grid: "#303030",
  axis: "#474747",
  series: ["#338ced", "#e76624"],
  // In dark mode "near zero" recedes toward the dark surface, so the ramp runs dark -> light.
  ramp: ["#222a35", "#0e3d7e", "#1757ac", "#2370cd", "#338ced", "#6aabf1", "#9dc8f7", "#cce3fd"],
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
}

export function Chart({ option, height, label, dimmed }: Props) {
  const ref = useRef<HTMLDivElement>(null);
  const chart = useRef<echarts.ECharts | null>(null);

  useEffect(() => {
    const el = ref.current!;
    const c = echarts.init(el, undefined, { renderer: "canvas" });
    chart.current = c;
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
