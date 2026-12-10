import { useMemo, useState } from "react";
import type { Bucket, Heatmap, Timeline } from "../api";
import { axisDefaults, Chart, esc, FONT, useTokens, type EChartsOption } from "../components/Chart";
import { Card, Empty, ErrorNote, FilterBar, Segmented, TableView } from "../components/ui";
import { fmtCount, fmtDay, fmtDuration } from "../format";
import { useApi, useNarrow } from "../hooks";
import { rangeDays, useRange } from "../range";

const WEEKDAYS = ["Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"];

export function OverTimePage() {
  return (
    <>
      <FilterBar />
      <TimelineCard />
      <HeatmapCard />
    </>
  );
}

function TimelineCard() {
  const { range, params } = useRange();
  const days = rangeDays(range);
  // Days up to ~4 months, weeks beyond (or for "all time"), unless the user picks one.
  const auto: Bucket = days !== null && days <= 120 ? "day" : "week";
  const [picked, setPicked] = useState<Bucket | null>(null);
  const bucket = picked ?? auto;
  const tl = useApi<Timeline>("/api/stats/timeline", { ...params, bucket });
  const t = useTokens();
  const points = tl.data?.bucket === bucket ? tl.data.points : [];

  const option = useMemo<EChartsOption>(() => {
    const d = axisDefaults(t);
    const label = (b: string) => (bucket === "day" ? fmtDay(b) : `Week of ${fmtDay(b)}`);
    const series = (name: string, key: "plays" | "skips", color: string, top: boolean) => ({
      name,
      type: "bar",
      stack: "total",
      barMaxWidth: 24,
      itemStyle: { color, borderRadius: top ? [4, 4, 0, 0] : 0, borderColor: t.surface, borderWidth: 1 },
      emphasis: { focus: "none", itemStyle: { opacity: 0.85 } },
      data: points.map((p) => p[key]),
    });
    return {
      textStyle: d.textStyle,
      grid: { left: 8, right: 8, top: 36, bottom: 8, containLabel: true },
      legend: {
        top: 0,
        left: 0,
        icon: "roundRect",
        itemWidth: 12,
        itemHeight: 12,
        textStyle: { color: t.textMuted, fontFamily: FONT },
      },
      tooltip: {
        ...d.tooltip,
        trigger: "axis",
        axisPointer: { type: "shadow", shadowStyle: { color: t.dark ? "rgba(255,255,255,0.06)" : "rgba(0,0,0,0.04)" } },
        formatter: (items: { dataIndex: number }[]) => {
          const p = points[items[0]?.dataIndex];
          if (!p) return "";
          const row = (color: string, value: string, name: string) =>
            `<div style="display:flex;align-items:center;gap:8px"><span style="width:10px;height:2px;background:${color}"></span><b>${value}</b> <span style="color:${t.textMuted}">${name}</span></div>`;
          return (
            `<div style="margin-bottom:4px;color:${t.textMuted}">${esc(label(p.bucket))}</div>` +
            row(t.series[0], fmtCount(p.plays), "plays") +
            row(t.series[1], fmtCount(p.skips), "skips") +
            `<div style="margin-top:4px;color:${t.textMuted}">${esc(fmtDuration(p.listening_ms))} listened</div>`
          );
        },
      },
      xAxis: {
        type: "category",
        data: points.map((p) => p.bucket),
        ...d.category,
        axisLabel: { ...d.category.axisLabel, formatter: (b: string) => fmtDay(b) },
      },
      yAxis: { type: "value", minInterval: 1, ...d.value },
      series: [series("Plays", "plays", t.series[0], false), series("Skips", "skips", t.series[1], true)],
    };
  }, [points, bucket, t]);

  return (
    <Card
      title="Plays and skips over time"
      subtitle={bucket === "day" ? "Per day" : "Per week, starting Monday"}
      actions={
        <Segmented
          label="Bucket size"
          value={bucket}
          options={[
            { id: "day", label: "Days" },
            { id: "week", label: "Weeks" },
          ]}
          onChange={setPicked}
        />
      }
    >
      <ErrorNote error={tl.error} />
      {tl.data && points.length === 0 ? (
        <Empty>No plays in this period.</Empty>
      ) : (
        <Chart option={option} height={280} label="Stacked columns of plays and skips per period" dimmed={tl.loading} />
      )}
      <TableView>
        <table>
          <thead>
            <tr>
              <th>{bucket === "day" ? "Day" : "Week of"}</th>
              <th className="num">Plays</th>
              <th className="num">Skips</th>
              <th className="num">Listening</th>
            </tr>
          </thead>
          <tbody>
            {points.map((p) => (
              <tr key={p.bucket}>
                <td>{fmtDay(p.bucket, { dateStyle: "medium" })}</td>
                <td className="num">{fmtCount(p.plays)}</td>
                <td className="num">{fmtCount(p.skips)}</td>
                <td className="num">{fmtDuration(p.listening_ms)}</td>
              </tr>
            ))}
          </tbody>
        </table>
      </TableView>
    </Card>
  );
}

function hourLabel(h: number): string {
  return `${String(h).padStart(2, "0")}:00`;
}

/** Heatmap cells hold minutes listened (music and podcasts), not play counts, so an
 * hour of podcasts weighs the same as an hour of songs. */
const minutes = (c: { listening_ms: number }) => Math.round(c.listening_ms / 60_000);

function HeatmapCard() {
  const { params } = useRange();
  const hm = useApi<Heatmap>("/api/stats/heatmap", params);
  const t = useTokens();
  const narrow = useNarrow();
  const cells = hm.data?.cells ?? [];
  const max = Math.max(1, ...cells.map(minutes));
  const total = cells.reduce((s, c) => s + c.listening_ms, 0);

  const option = useMemo<EChartsOption>(() => {
    const d = axisDefaults(t);
    return {
      textStyle: d.textStyle,
      grid: { left: 8, right: 8, top: 8, bottom: 56, containLabel: true },
      tooltip: {
        ...d.tooltip,
        formatter: (p: { data: [number, number, number] }) => {
          const [hour, row] = p.data;
          const c = cells.find((x) => x.hour === hour && x.weekday === row);
          if (!c) return "";
          return (
            `<div style="margin-bottom:4px;color:${t.textMuted}">${WEEKDAYS[row]} ${hourLabel(hour)}–${hourLabel((hour + 1) % 24)}</div>` +
            `<b>${esc(fmtDuration(c.listening_ms))}</b> <span style="color:${t.textMuted}">listened</span><br>` +
            `<span style="color:${t.textMuted}">Music: ${esc(fmtDuration(c.music_ms))} · ${fmtCount(c.plays)} plays, ${fmtCount(c.skips)} skips</span><br>` +
            `<span style="color:${t.textMuted}">Podcasts: ${esc(fmtDuration(c.podcast_ms))}</span>`
          );
        },
      },
      xAxis: {
        type: "category",
        data: Array.from({ length: 24 }, (_, h) => h),
        ...d.category,
        axisLine: { show: false },
        axisLabel: { ...d.category.axisLabel, interval: 2, formatter: (h: number) => hourLabel(h) },
      },
      yAxis: {
        type: "category",
        data: WEEKDAYS,
        inverse: true,
        ...d.category,
        axisLine: { show: false },
      },
      visualMap: {
        type: "continuous",
        min: 0,
        max,
        orient: "horizontal",
        left: "center",
        bottom: 0,
        itemHeight: narrow ? 100 : 160,
        itemWidth: 10,
        calculable: false,
        text: [fmtDuration(max * 60_000), "0 min"],
        textStyle: { color: t.textMuted, fontFamily: FONT, fontSize: 11 },
        inRange: { color: t.ramp },
      },
      series: [
        {
          type: "heatmap",
          // [hour, weekday, minutes]
          data: cells.map((c) => [c.hour, c.weekday, minutes(c)]),
          itemStyle: { borderColor: t.surface, borderWidth: narrow ? 1 : 2, borderRadius: narrow ? 2 : 3 },
          emphasis: { itemStyle: { borderColor: t.text, borderWidth: 1 } },
        },
      ],
    };
  }, [cells, max, t, narrow]);

  return (
    <Card title="When you listen" subtitle={`Minutes listened (music and podcasts) by weekday and hour, in your time zone (${params.tz})`}>
      <ErrorNote error={hm.error} />
      {hm.data && total === 0 ? (
        <Empty>Nothing listened to in this period.</Empty>
      ) : (
        <Chart option={option} height={300} label="Heatmap of minutes listened by weekday and hour" dimmed={hm.loading} />
      )}
      <TableView>
        <table>
          <thead>
            <tr>
              <th>Hour (minutes)</th>
              {WEEKDAYS.map((w) => (
                <th key={w} className="num">
                  {w}
                </th>
              ))}
            </tr>
          </thead>
          <tbody>
            {Array.from({ length: 24 }, (_, h) => (
              <tr key={h}>
                <td>{hourLabel(h)}</td>
                {WEEKDAYS.map((w, wd) => (
                  <td key={w} className="num">
                    {fmtCount(minutes(cells.find((c) => c.hour === h && c.weekday === wd) ?? { listening_ms: 0 }))}
                  </td>
                ))}
              </tr>
            ))}
          </tbody>
        </table>
      </TableView>
    </Card>
  );
}
