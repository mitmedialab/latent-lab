export type GeometryMode = 'centroid' | 'lines' | 'polygons' | 'aligned';

export interface GeometryOption {
  value: GeometryMode;
  label: string;
}

export const GEOMETRY_OPTIONS: GeometryOption[] = [
  { value: 'centroid', label: 'Centroid' },
  { value: 'lines', label: 'Lines' },
  { value: 'polygons', label: 'Polygons' },
  // Shared-baseline layout: x = position within the trajectory, y = how
  // much more the chunk deviates from the success spine than is typical
  // at that stage (robust z of the DTW deviation). Requires
  // `make backfill-trajectory-alignment`; falls back to flat spread
  // lines when the columns are absent.
  { value: 'aligned', label: 'Aligned' },
];
