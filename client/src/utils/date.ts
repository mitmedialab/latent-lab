import { DateTime } from 'luxon';

const COMMON_DATE_FORMATS = [
  'yyyy',
  'yyyy-MM-dd',
  'MM/dd/yyyy',
  'dd/MM/yyyy',
  'yyyy/MM/dd',
] as const;

export function isValidDateString(value: string): boolean {
  return COMMON_DATE_FORMATS.some(
    (format) => DateTime.fromFormat(value, format).isValid
  );
}
