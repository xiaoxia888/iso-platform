/** Display precision only; modelling and point matching use the original numbers. */
export function coordinateText(value: string | number[] | null | undefined): string {
  if (value == null || value === '') return ''
  const parts = Array.isArray(value) ? value : value.trim().split(/[,，;；\s]+/).map(Number)
  if (parts.length !== 3 || !parts.every(Number.isFinite)) return Array.isArray(value) ? '' : value
  return parts.map(part => (Math.abs(part) < .005 ? 0 : part).toFixed(2)).join(',')
}

export function weldCellText(label: string, value: string | number | null | undefined): string | number {
  return ['元件1坐标', '元件2坐标', '焊点位置'].includes(label) ? coordinateText(value == null ? '' : String(value)) : value ?? ''
}
