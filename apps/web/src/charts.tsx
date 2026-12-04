import { useEffect, useRef } from "react";
import * as echarts from "echarts/core";
import { BarChart, LineChart } from "echarts/charts";
import { GridComponent, TooltipComponent, DataZoomComponent, AriaComponent, LegendComponent } from "echarts/components";
import { CanvasRenderer } from "echarts/renderers";
import type { ChartSpec } from "./api";

echarts.use([BarChart, LineChart, GridComponent, TooltipComponent, DataZoomComponent, AriaComponent, LegendComponent, CanvasRenderer]);

export function Graph({ title, unit, points, line = false, onPoint, alternate, name, stacked = false }: {
  title: string;
  unit: string;
  points: { label: string; value: string | null; forecast?: boolean }[];
  line?: boolean;
  onPoint?: (index: number, series: number) => void;
  alternate?: { name: string; values: (string | null)[] };
  name?: string;
  stacked?: boolean;
}) {
  const host = useRef<HTMLDivElement>(null);
  useEffect(() => {
    if (!host.current) return;
    const chart = echarts.init(host.current);
    chart.setOption({
      animation: false,
      aria: { enabled: true },
      textStyle: { fontFamily: '"Microsoft YaHei", "PingFang SC", sans-serif', color: "#48616a" },
      grid: { left: 12, right: 20, top: alternate ? 48 : 25, bottom: points.length > 9 ? 45 : 14, containLabel: true },
      legend: { show: Boolean(alternate) },
      tooltip: { trigger: "axis", renderMode: "richText" },
      xAxis: { type: "category", data: points.map(point => point.label), axisLabel: { hideOverlap: true } },
      yAxis: { name: unit, type: "value", max: stacked && unit === "%" ? 100 : undefined,
        splitLine: { lineStyle: { color: "#dee8e8" } } },
      dataZoom: points.length > 9 ? [{ type: "inside" }, { type: "slider", height: 16 }] : [],
      series: [{
        name: name ?? title, type: line ? "line" : "bar", stack: stacked ? "composition" : undefined,
        barMaxWidth: 42, lineStyle: { color: "#17655f", type: points.some(point => point.forecast) ? "dashed" : "solid" },
        itemStyle: { color: "#17655f" },
        data: points.map(point => ({
          value: point.value == null ? null : Number(point.value), itemStyle: { color: point.forecast ? "#ab6836" : "#17655f" },
        })),
      }, ...(alternate ? [{
        name: alternate.name, type: line ? "line" : "bar", stack: stacked ? "composition" : undefined,
        barMaxWidth: 42, itemStyle: { color: "#6899ba" }, lineStyle: { type: "dashed" },
        data: alternate.values.map(value => value == null ? null : Number(value)),
      }] : [])],
    });
    chart.on("click", event => {
      if (event.seriesIndex != null && event.dataIndex != null) onPoint?.(event.dataIndex, event.seriesIndex);
    });
    const observer = new ResizeObserver(() => chart.resize());
    observer.observe(host.current);
    return () => { observer.disconnect(); chart.dispose(); };
  }, [title, unit, points, line, onPoint, alternate, name, stacked]);
  return <div className="graph" ref={host} role="img" aria-label={`${title}，单位 ${unit}`} />;
}

export function ReportChart({ spec, fileBase, inspect }: {
  spec: ChartSpec;
  fileBase: string;
  inspect: (claimId: string) => void;
}) {
  return <figure className="figure">
    <div className="line-between"><h3>{spec.title}</h3><a href={`${fileBase}/charts/${spec.id}.csv`}>数据 CSV ↓</a></div>
    <Graph title={spec.title} unit={spec.unit} points={spec.points.map(point => ({
      label: point.label, value: point.displayed_value, forecast: point.value_type.includes("forecast") || point.value_type.includes("estimate"),
    }))} onPoint={index => inspect(spec.points[index].claim_id)} />
    <figcaption>{spec.as_of} · {spec.unit} · {spec.calculation}</figcaption>
  </figure>;
}
