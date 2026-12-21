import { useEffect, useRef } from 'react';
import { init, use } from 'echarts/core';
import type { EChartsCoreOption } from 'echarts/core';
import { HeatmapChart, LineChart } from 'echarts/charts';
import { DataZoomComponent, GridComponent, ToolboxComponent, TooltipComponent, VisualMapComponent } from 'echarts/components';
import { CanvasRenderer } from 'echarts/renderers';

use([HeatmapChart, LineChart, DataZoomComponent, GridComponent,
  ToolboxComponent, TooltipComponent, VisualMapComponent, CanvasRenderer]);

export type Kind = 'wave' | 'stft' | 'mel';
type Base = { shape: number[]; x_seconds: number[]; unit: string };
export type Wave = Base & { min: number[]; max: number[] };
export type Heat = Base & { y: number[]; y_unit: string; values: number[][]; reference_power: number; floor_db: number };
export type Artifact = Wave | Heat;

const grid = { left: 76, right: 47, top: 43, bottom: 84 };
const axisLabel = { color: '#a8b8d1' };
const unitStyle = { color: '#a8b8d1' };
const tooltip = { confine: true, backgroundColor: '#142138', borderColor: '#365072', textStyle: { color: '#edf2ff' } };

function option(artifact: Artifact, title: string): EChartsCoreOption {
  const common = {
    animation: false, grid, backgroundColor: '#0d1528',
    toolbox: { right: 14, top: 8, iconStyle: { borderColor: '#a8b8d1' },
      feature: { saveAsImage: { title: '下载 PNG', name: `AudioMind-${title}` }, restore: { title: '还原缩放' } } },
  };
  const zoom = [{ type: 'inside', xAxisIndex: 0 },
    { type: 'slider', xAxisIndex: 0, bottom: 8, height: 18, showDetail: true, brushSelect: false }];
  if ('min' in artifact) {
    return {
      ...common,
      xAxis: { type: 'value', name: '秒', nameLocation: 'middle', nameGap: 30, nameTextStyle: unitStyle, axisLabel },
      yAxis: { type: 'value', name: '归一化振幅', nameTextStyle: unitStyle, axisLabel,
        splitLine: { lineStyle: { color: '#23334d' } } },
      tooltip: { ...tooltip, trigger: 'axis', valueFormatter: (value: unknown) => Number(value).toFixed(5) },
      dataZoom: zoom,
      series: [
        { type: 'line', name: '最大值', showSymbol: false, color: '#66e0dc', data: artifact.x_seconds.map((x, i) => [x, artifact.max[i]]) },
        { type: 'line', name: '最小值', showSymbol: false, color: '#81a0fc', data: artifact.x_seconds.map((x, i) => [x, artifact.min[i]]) },
      ],
    };
  }
  return {
    ...common,
    xAxis: { type: 'category', data: artifact.x_seconds.map(x => x.toFixed(3)), name: '秒',
      nameLocation: 'middle', nameGap: 30, nameTextStyle: unitStyle, axisLabel },
    yAxis: { type: 'category', data: artifact.y.map(y => Number(y.toFixed(2)).toString()),
      name: artifact.y_unit, nameTextStyle: unitStyle, axisLabel },
    dataZoom: [...zoom, { type: 'inside', yAxisIndex: 0, filterMode: 'none' },
      { type: 'slider', yAxisIndex: 0, filterMode: 'none', right: 6, width: 12, showDetail: false, brushSelect: false }],
    visualMap: { type: 'continuous', min: artifact.floor_db, max: 0, orient: 'horizontal',
      left: 'center', top: 5, itemHeight: 125, itemWidth: 9, text: ['0 dB', `${artifact.floor_db} dB`],
      textStyle: unitStyle, inRange: { color: ['#172442', '#3b398a', '#1e819d', '#63d4b8', '#f5df83'] } },
    tooltip: { ...tooltip, formatter: (point: { value: [number, number, number] }) => {
      const [x, y, db] = point.value;
      return `${artifact.x_seconds[x].toFixed(3)} 秒 · ${artifact.y[y].toFixed(2)} ${artifact.y_unit}<br>${db.toFixed(2)} dB`;
    } },
    series: [{ type: 'heatmap', progressive: 3000, data: artifact.values.flatMap((row, y) =>
      row.map((db, x) => [x, y, db])) }],
  };
}

export default function AudioChart({ artifact, title }: { artifact: Artifact; title: string }) {
  const element = useRef<HTMLDivElement>(null);
  useEffect(() => {
    if (!element.current) return;
    const chart = init(element.current, undefined, { renderer: 'canvas' });
    chart.setOption(option(artifact, title));
    const monitor = new ResizeObserver(() => chart.resize());
    monitor.observe(element.current);
    return () => {
      monitor.disconnect();
      chart.dispose();
    };
  }, [artifact, title]);
  return <div className="audio-chart" ref={element} role="img" aria-label={`${title} 图表`} />;
}
