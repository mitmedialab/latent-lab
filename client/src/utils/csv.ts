import { parse, unparse } from 'papaparse';

import { DataValue } from '@/types/Dataset';
import { ColumnType } from '@/types/table';

import { detectColumnTypes } from './table';

export async function parseCSVFile(file: File): Promise<{
  data: DataValue[];
  fieldTypes: Record<string, ColumnType>;
  name: string;
}> {
  return new Promise((resolve, reject) => {
    parse<DataValue>(file, {
      header: true,
      dynamicTyping: false,
      skipEmptyLines: true,
      complete: (results) => {
        if (results.errors.length > 0) {
          reject(new Error('Failed to parse CSV file'));
          return;
        }

        const { data, meta } = results;

        const fields = meta.fields || Object.keys(data[0] || {});
        const fieldTypes = detectColumnTypes(data, fields);
        resolve({ data, fieldTypes, name: file.name });
      },
      error: () => {
        reject(new Error('Failed to read CSV file'));
      },
    });
  });
}

export async function parseCSVString(csvString: string): Promise<{
  data: DataValue[];
  fieldTypes: Record<string, ColumnType>;
}> {
  return new Promise((resolve, reject) => {
    parse<DataValue>(csvString, {
      header: true,
      dynamicTyping: false,
      skipEmptyLines: true,
      complete: (results) => {
        if (results.errors.length > 0) {
          reject(new Error('Failed to parse CSV string'));
          return;
        }

        const { data, meta } = results;

        const fields = meta.fields || Object.keys(data[0] || {});
        const fieldTypes = detectColumnTypes(data, fields);
        resolve({ data, fieldTypes });
      },
      error: () => {
        reject(new Error('Failed to read CSV string'));
      },
    });
  });
}

export function createCSVString( data: DataValue[]): string {
  const csvContent = unparse(data, {
    header: true,
  });

  return csvContent;
}
