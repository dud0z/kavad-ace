export type ChartRange = readonly [number, number];
export type ChartView = { x: ChartRange; y: ChartRange };

export function fitRange(range: ChartRange, full: ChartRange): ChartRange {
  const span = Math.min(full[1] - full[0], Math.max((full[1] - full[0]) / 10000, range[1] - range[0]));
  const low = Math.max(full[0], Math.min(full[1] - span, range[0]));
  return [low, low + span];
}

export function zoomRange(range: ChartRange, full: ChartRange, factor: number, anchor = (range[0] + range[1]) / 2): ChartRange {
  return fitRange([anchor + (range[0] - anchor) * factor, anchor + (range[1] - anchor) * factor], full);
}

export function moveRange(range: ChartRange, full: ChartRange, distance: number): ChartRange {
  return fitRange([range[0] + distance, range[1] + distance], full);
}

export function revealRange(range: ChartRange, full: ChartRange, value: number): ChartRange {
  return value >= range[0] && value <= range[1] ? range : moveRange(range, full, value - (range[0] + range[1]) / 2);
}

export function chartNumber(value: number): string {
  return Number(value.toPrecision(4)).toLocaleString('ko-KR', { maximumSignificantDigits: 4 });
}
