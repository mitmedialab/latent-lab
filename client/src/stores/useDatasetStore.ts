import { create } from 'zustand';

import { DataTransformation, DataValue } from '@/types/Dataset';
import { ColumnType, PreviewColumn } from '@/types/table';
import { getFirstColumnName } from '@/utils/table';

interface DatasetState {
  originalData: DataValue[];
  transformations: DataTransformation[];
  dataTypes: Record<string, ColumnType>;
  name: string;
  embeddingField: string;
}

interface TransformationContext {
  onTransform?: (data: DataValue[]) => void;
}

interface DatasetStore extends DatasetState {
  setInitialData: (
    data: DataValue[],
    fieldTypes: Record<string, ColumnType>,
    name: string
  ) => void;
  applyTransformation: (
    transformation: DataTransformation,
    context?: TransformationContext
  ) => void;
  removeTransformation: (
    transformationId: string,
    context?: TransformationContext
  ) => void;
  getCurrentData: (transformations?: DataTransformation[]) => DataValue[];
  getColumns: () => PreviewColumn[];
  reset: () => void;
  setEmbeddingField: (field: string) => void;
  setDataTypes: (types: Record<string, ColumnType>) => void;
}

export const useDatasetStore = create<DatasetStore>((set, get) => ({
  originalData: [],
  transformations: [],
  name: '',
  dataTypes: {},
  embeddingField: '',

  setInitialData: (data, fieldTypes, name) => {
    set({
      originalData: data,
      dataTypes: fieldTypes,
      name,
      transformations: [],
      embeddingField: getFirstColumnName(data),
    });
  },

  setEmbeddingField: (field) => {
    set({ embeddingField: field });
  },

  setDataTypes: (types: Record<string, ColumnType>) => {
    set({ dataTypes: types });
  },

  applyTransformation: (transformation, context) => {
    set((state) => {
      const newTransformations = [...state.transformations, transformation];

      if (context?.onTransform) {
        context.onTransform(state.originalData);
      }

      return { transformations: newTransformations };
    });
  },

  removeTransformation: (transformationId, context) => {
    set((state) => {
      const newTransformations = state.transformations.filter(
        (t) => t.id !== transformationId
      );

      if (context?.onTransform) {
        context.onTransform(state.originalData);
      }

      return { transformations: newTransformations };
    });
  },

  getCurrentData: (transformations) => {
    const state = get();

    if (transformations) {
      return transformations.reduce(
        (data, transformation) => transformation.apply(data),
        state.originalData
      );
    }

    return state.transformations.reduce(
      (data, transformation) => transformation.apply(data),
      state.originalData
    );
  },

  getColumns: () => {
    const state = get();
    const currentData = state.getCurrentData();
    const dataTypes = state.dataTypes;

    if (currentData.length === 0) return [];

    const columnNames = Object.keys(currentData[0]);

    return columnNames.map((name) => ({
      name,
      type: dataTypes[name] || 'unknown',
    }));
  },

  reset: () => {
    set(() => ({
      transformations: [],
    }));
  },
}));
