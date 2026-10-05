import { useRouter } from 'next/navigation';
import { useCallback, useMemo, useEffect } from 'react';

import { useDatasetStore } from '@/stores/useDatasetStore';
import { useFilterStore } from '@/stores/useFilterStore';
import { useSelectionStore } from '@/stores/useSelectionStore';
import { useUploadStore } from '@/stores/useUploadStore';
import { useColumnMappingStore } from '@/stores/useColumnMappingStore';
import { AdvancedSettings, ColumnFilter } from '@/types/table';
import {
    createRenameColumnTransformation,
    createSelectionTransformation,
    createFilterTransformation,
    createRemoveIncompleteTransformation,
} from '@/utils/transformations';
import { generateRandomSlug } from '@/utils/slugs';
import { CSVMetaDataFields, UploadCSVFormData } from '@/types/UploadFormData';
import { createCSVString } from '@/utils/csv';
export interface UploadCSVFormValues {
    name: string;
    embeddingField: string;
    description: string;
    private: boolean;
    topics?: string;
}

export function useDatasetManager() {
    const router = useRouter();
    const { selectedColumns, selectedRows } = useSelectionStore();
    const { setUploadData } = useUploadStore();
    const {
        setColumnFilters,
        columnFilters,
        setRemoveIncompleteRowsFilter,
        removeIncompleteRowsFilter,
    } = useFilterStore();

    const {
        getCurrentData,
        applyTransformation,
        getColumns,
        transformations,
        dataTypes,
        embeddingField,
        setEmbeddingField,
        setDataTypes,
        name,
    } = useDatasetStore();

    const { columnMappings } = useColumnMappingStore();

    const data = useMemo(
        () => getCurrentData(),
        [getCurrentData, transformations]
    );
    const columns = useMemo(() => getColumns(), [getColumns, transformations]);

    const handleUpdateDataTypes = useCallback(
        (oldName: string, newName: string) => {
            const updatedTypes = { ...dataTypes };

            if (updatedTypes[oldName]) {
                updatedTypes[newName] = updatedTypes[oldName];
                delete updatedTypes[oldName];
            }

            setDataTypes(updatedTypes);
        },
        [dataTypes, setDataTypes]
    );

    const handleUpdateEmbeddingField = useCallback(
        (oldName: string, newName: string) => {
            if (embeddingField === oldName) {
                setEmbeddingField(newName);
            }
        },
        [embeddingField, setEmbeddingField]
    );

    const handleUpdateFilters = useCallback(
        (oldName: string, newName: string) => {
            const updatedFilters = columnFilters.map((filter) => {
                if (filter.id === oldName) {
                    return { ...filter, id: newName };
                }
                return filter;
            });

            setColumnFilters(updatedFilters);
        },
        [columnFilters, setColumnFilters]
    );

    const handleRenameColumn = useCallback(
        (oldName: string, newName: string) => {
            applyTransformation(
                createRenameColumnTransformation(oldName, newName)
            );
            handleUpdateEmbeddingField(oldName, newName);
            handleUpdateDataTypes(oldName, newName);
            handleUpdateFilters(oldName, newName);
        },
        [
            applyTransformation,
            dataTypes,
            embeddingField,
            handleUpdateEmbeddingField,
            handleUpdateDataTypes,
            handleUpdateFilters,
        ]
    );

    const handleSetColumnFilters = useCallback(
        (filters: ColumnFilter[]) => {
            setColumnFilters(filters);
        },
        [setColumnFilters]
    );

    const handleSetRemoveIncompleteRowsFilter = useCallback(
        (removeIncompleteRows: boolean) => {
            setRemoveIncompleteRowsFilter(removeIncompleteRows);
        },
        [setRemoveIncompleteRowsFilter]
    );

    const handleDatasetSubmit = useCallback(
        async (values: UploadCSVFormValues & AdvancedSettings) => {
            let localData = [...data];

            // 1. We MUST start the selection transformation first (since we need stable references to the data)
            if (selectedRows.size > 0 || selectedColumns.size > 0) {
                const selectionTransformation = createSelectionTransformation(
                    selectedRows,
                    selectedColumns
                );
                localData = selectionTransformation.apply(localData);
            }

            // 2. Apply incomplete rows filter
            if (removeIncompleteRowsFilter) {
                const removeIncompleteTransformation =
                    createRemoveIncompleteTransformation();
                localData = removeIncompleteTransformation.apply(localData);
            }

            // 3. Apply column filters last
            if (columnFilters.length > 0) {
                const filterTransformation =
                    createFilterTransformation(columnFilters);
                localData = filterTransformation.apply(localData);
            }

            try {
                const csvString = createCSVString(localData);

                const metadata: CSVMetaDataFields = {
                    link: values.linkUrl ? values.linkUrl : undefined,
                    image: values.imageUrl ? values.imageUrl : undefined,
                    date: values.date ? values.date : undefined,
                    text: values.embeddingField,
                    title: values.title,
                    group: values.group,
                };

                const formData: UploadCSVFormData = {
                    name: values.name,
                    slug: generateRandomSlug(),
                    description: values.description,
                    public: !values.private,
                    topics: values.topics
                        ? values.topics.split(',').map((t) => t.trim())
                        : [],
                };

                setUploadData(csvString, formData, metadata, { type: 'csv' });
                router.push('/upload-progress');
            } catch (error) {
                console.error('Error submitting dataset:', error);
            }
        },
        [
            data,
            name,
            selectedRows,
            selectedColumns,
            columnFilters,
            removeIncompleteRowsFilter,
        ]
    );

    useEffect(() => {
        if (columnMappings && columnMappings.embedding) {
          setEmbeddingField(columnMappings.embedding);
        }
      }, [columnMappings, setEmbeddingField]);

    return {
        handleRenameColumn,
        data,
        columns,
        embeddingField,
        handleDatasetSubmit,
        handleSetColumnFilters,
        columnFilters,
        removeIncompleteRowsFilter,
        handleSetRemoveIncompleteRowsFilter,
    };
}
