import classNames from 'classnames';
import { useVirtualizer, VirtualItem } from '@tanstack/react-virtual';
import { useRef, useMemo } from 'react';

import { Icon } from '@/components/ui/icons';
import { Modal } from '@/components/ui/modal';
import { useFilesSelectionStore } from '@/stores/useFilesSelectionStore';
import { useFilesStore } from '@/stores/useFilesStore';
import { FileTableData } from '@/types/files';
import { getFileExtension } from '@/utils/files';
import { getFileCategory, getCategoryDisplayName, FileCategory, getFileIcon } from '@/utils/fileTypes';

const ITEM_HEIGHT = 27;

interface ViewFilesModalProps {
    onClose: () => void;
    onFileClick: (file: FileTableData) => void;
}

interface FileItemProps {
    file: FileTableData;
    onFileClick: (file: FileTableData) => void;
    selectedRows: Set<string>;
    virtualRow: VirtualItem;
    handleRemoveFile: (file: FileTableData) => void;
}

const RemovableFileItem = ({
    file,
    onFileClick,
    selectedRows,
    virtualRow,
    handleRemoveFile,
}: FileItemProps) => {
    const iconName = getFileIcon(file.fileType);
    
    return (
        <div
            key={file.id}
            onClick={() => onFileClick(file)}
            className={classNames(
                'group w-full',
                'absolute flex rounded hover:bg-custom-gray-50 cursor-pointer',
                {
                    'bg-custom-red-100 hover:bg-custom-red-100':
                        selectedRows.has(file.id),
                }
            )}
            style={{
                height: `${virtualRow.size}px`,
                transform: `translateY(${virtualRow.start}px)`,
            }}
        >
            <div className="flex items-center justify-between w-full px-2">
                <div className="flex items-center gap-2">
                    <Icon
                        name={iconName as any}
                        size={16}
                        className="text-custom-gray-600 shrink-0"
                    />
                    <span className="font-semibold leading-none text-custom-gray-900 truncate max-w-[180px]">
                        {file.fileName}
                    </span>
                </div>
                <button
                    className="m-0 p-0  shrink-0 bg-transparent hidden group-hover:inline-flex text-custom-gray-400 hover:text-red-500"
                    onClick={(e) => {
                        e.stopPropagation();
                        handleRemoveFile(file);
                    }}
                >
                    <Icon size={16} name="remove" />
                </button>
            </div>
        </div>
    );
};

interface FileCategoryColumnProps {
    title: string;
    files: FileTableData[];
    onFileClick: (file: FileTableData) => void;
    selectedRows: Set<string>;
    handleRemoveFile: (file: FileTableData) => void;
}

const FileCategoryColumn = ({
    title,
    files,
    onFileClick,
    selectedRows,
    handleRemoveFile,
}: FileCategoryColumnProps) => {
    const containerRef = useRef<HTMLDivElement>(null);
    
    const virtualizer = useVirtualizer({
        count: files.length,
        getScrollElement: () => containerRef.current,
        estimateSize: () => ITEM_HEIGHT,
    });

    return (
        <div className="flex flex-col h-full bg-white rounded-lg">
            <div className="flex items-center justify-between mb-2">
                <h3 className="text-custom-gray-900 m-0 p-0 text-sm font-semibold">{title}</h3>
                <span className="bg-custom-gray-300 text-custom-gray-900 text-xs p-1 rounded-md leading-none">
                    {files.length}
                </span>
            </div>
            <div
                ref={containerRef}
                className="flex-1 overflow-y-auto relative min-h-0"
            >
                <div
                    className="absolute inset-0 w-full"
                    style={{
                        height: `${virtualizer.getTotalSize()}px`,
                    }}
                >
                    {virtualizer.getVirtualItems().map((virtualRow) => {
                        const file = files[virtualRow.index];
                        return (
                            <RemovableFileItem
                                key={file.id}
                                file={file}
                                onFileClick={onFileClick}
                                selectedRows={selectedRows}
                                virtualRow={virtualRow}
                                handleRemoveFile={handleRemoveFile}
                            />
                        );
                    })}
                </div>
            </div>
        </div>
    );
};

export function ViewFilesModal({ onClose, onFileClick }: ViewFilesModalProps) {
    const { tableData, excludedFiles } = useFilesStore();
    const { toggleRowSelection, selectedRows } = useFilesSelectionStore();

    // Group files by category
    const filesByCategory = useMemo(() => {
        const groups: Record<FileCategory, FileTableData[]> = {
            pdf: [],
            txt: [],
            code: [],
            spreadsheet: [],
            image: [],
            document: [],
            unknown: [],
        };
        
        for (const file of tableData) {
            const category = getFileCategory(file.fileType);
            groups[category].push(file);
        }
        
        return groups;
    }, [tableData]);

    // Get non-empty categories
    const nonEmptyCategories = useMemo(() => {
        const categories: FileCategory[] = ['pdf', 'document', 'txt', 'code', 'spreadsheet', 'image'];
        return categories.filter(cat => filesByCategory[cat].length > 0);
    }, [filesByCategory]);

    const excludedContainerRef = useRef<HTMLDivElement>(null);

    const excludedVirtualizer = useVirtualizer({
        count: excludedFiles.length,
        getScrollElement: () => excludedContainerRef.current,
        estimateSize: () => ITEM_HEIGHT,
    });

    const handleRemoveFile = (file: FileTableData) => {
        toggleRowSelection(file.id);
    };

    // Calculate grid columns based on number of categories + excluded
    const totalColumns = nonEmptyCategories.length + (excludedFiles.length > 0 ? 1 : 0);
    const gridCols = Math.min(totalColumns, 4); // Max 4 columns

    return (
        <Modal modalId="view-files" title="Uploaded Files" onClose={onClose}>
            <p className="text-sm text-custom-gray-600 mb-4 p-0 m-0 font-normal">
                Browse the files you have uploaded
            </p>

            <div 
                className="grid gap-4 h-[500px]"
                style={{ gridTemplateColumns: `repeat(${gridCols}, minmax(0, 1fr))` }}
            >
                {nonEmptyCategories.map(category => (
                    <FileCategoryColumn
                        key={category}
                        title={getCategoryDisplayName(category)}
                        files={filesByCategory[category]}
                        onFileClick={onFileClick}
                        selectedRows={selectedRows}
                        handleRemoveFile={handleRemoveFile}
                    />
                ))}

                {excludedFiles.length > 0 && (
                    <div className="flex flex-col h-full bg-white rounded-lg">
                        <div className="flex items-center justify-between mb-2">
                            <h3 className="text-custom-gray-900 m-0 p-0 text-sm font-semibold">
                                Excluded
                            </h3>
                            <span className="bg-custom-gray-300 text-custom-red-500 text-xs p-1 rounded-md leading-none">
                                {excludedFiles.length}
                            </span>
                        </div>
                        <div
                            ref={excludedContainerRef}
                            className="flex-1 overflow-y-auto relative min-h-0"
                        >
                            <div
                                className="absolute inset-0 w-full"
                                style={{
                                    height: `${excludedVirtualizer.getTotalSize()}px`,
                                }}
                            >
                                {excludedVirtualizer
                                    .getVirtualItems()
                                    .map((virtualRow) => {
                                        const file = excludedFiles[virtualRow.index];
                                        return (
                                            <div
                                                key={file.name}
                                                className="absolute w-full group flex items-center justify-between rounded hover:bg-custom-gray-50"
                                                style={{
                                                    height: `${virtualRow.size}px`,
                                                    transform: `translateY(${virtualRow.start}px)`,
                                                }}
                                            >
                                                <div className="flex items-center gap-2 px-2">
                                                    <span className="font-semibold leading-none text-custom-gray-900 truncate max-w-[150px]">
                                                        {file.name}
                                                    </span>
                                                </div>
                                            </div>
                                        );
                                    })}
                            </div>
                        </div>
                    </div>
                )}
            </div>
        </Modal>
    );
}
