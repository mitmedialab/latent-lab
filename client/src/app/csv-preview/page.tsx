'use client';

import { ConfigurationForm } from '@/components/features/preview/csv/ConfigurationForm';
import { PreviewCSVTable } from '@/components/features/preview/csv/PreviewCSVTable';
import { useDatasetManager } from '@/hooks/useDatasetManager';

export default function CsvPreviewPage() {
    const {
        data,
        columns,
        handleRenameColumn,
        handleDatasetSubmit,
        handleSetColumnFilters,
        columnFilters,
        handleSetRemoveIncompleteRowsFilter,
        removeIncompleteRowsFilter,
    } = useDatasetManager();

    return (
        <main className="h-screen overflow-y-auto bg-black">
            <div className="min-h-full w-full pt-[120px]">
                <div className="w-full max-w-[1400px] mx-auto">
                    <h1 className="p-0 m-0 text-5xl font-bold mb-12 text-white font-sans text-center">
                        Create a New Dataset
                    </h1>

                    <div className="bg-[#1E1E1E] rounded-[10px] p-8">
                        <div className="grid grid-cols-3 gap-4">
                            <div className="bg-[#ffffff]/95 rounded-lg min-h-[750px] max-h-[750px] flex">
                                <ConfigurationForm
                                    data={data}
                                    columns={columns}
                                    onSubmit={handleDatasetSubmit}
                                />
                            </div>

                            <PreviewCSVTable
                                data={data}
                                columns={columns}
                                onRenameColumn={handleRenameColumn}
                                onSetColumnFilters={handleSetColumnFilters as any}
                                columnFilters={columnFilters}
                                onSetRemoveIncompleteRowsFilter={
                                    handleSetRemoveIncompleteRowsFilter
                                }
                                removeIncompleteRowsFilter={
                                    removeIncompleteRowsFilter
                                }
                            />
                        </div>
                    </div>
                </div>
            </div>
        </main>
    );
}
