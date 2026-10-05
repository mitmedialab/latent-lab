'use client';

import { FilesConfigurationForm } from '@/components/features/preview/files/FilesConfigurationForm';
import { PreviewFilesTable } from '@/components/features/preview/files/PreviewFilesTable';
import { useFilesManager } from '@/hooks/useFilesManager';

export default function FilesPreviewPage() {
    const { data, handleFilesSubmit, excludedFiles } = useFilesManager();

    return (
        <main className="h-screen overflow-y-auto bg-black">
            <div className="min-h-full w-full pt-[120px]">
                <div className="w-full max-w-[1400px] mx-auto">
                    <h1 className="text-5xl font-bold mb-12 text-white font-sans text-center m-0 p-0">
                        Create a New Dataset
                    </h1>

                    <div className="bg-[#1E1E1E] rounded-[10px] p-8">
                        <div className="grid grid-cols-3 gap-4">
                            <div className="bg-[#ffffff]/95 rounded-lg min-h-[750px] max-h-[750px] flex">
                                <FilesConfigurationForm
                                    onSubmit={handleFilesSubmit}
                                    data={data}
                                    excludedFiles={excludedFiles}
                                />
                            </div>

                            <div className="col-span-2">
                                <PreviewFilesTable data={data} />
                            </div>
                        </div>
                    </div>
                </div>
            </div>
        </main>
    );
}
