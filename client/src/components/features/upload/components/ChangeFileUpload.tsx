import classNames from 'classnames';
import { useDropzone, DropzoneOptions } from 'react-dropzone';
import { Button } from '@/components/ui/button';
import { IoMdCheckmarkCircleOutline } from 'react-icons/io';

interface ChangeFileUploadProps extends DropzoneOptions {
    acceptText: string;
    onResetUpload: () => void;
    uploadedType?: string | null;
}

export const ChangeFileUpload = ({
    acceptText,
    onResetUpload,
    uploadedType,
    ...dropzoneProps
}: ChangeFileUploadProps) => {
    const { getRootProps, getInputProps, isDragActive } = useDropzone({
        ...dropzoneProps,
        maxFiles: 1,
        noClick: true,
    });

    return (
        <div
            {...getRootProps()}
            className={classNames(
                'border-2 border-solid border-custom-gray-200 rounded-lg text-center cursor-pointer hover:border-gray-300 transition-colors py-12', // fixed height
                { 'bg-custom-blue-400': isDragActive }
            )}
        >
            <input {...getInputProps()} />
            <div className="flex flex-col items-center justify-center px-2 gap-6 flex-1 h-full">
                <IoMdCheckmarkCircleOutline className="text-white w-10 h-10 h-[85px]" />
                <div className="text-white font-semibold">
                    {uploadedType
                        ? `${uploadedType} uploaded`
                        : `${acceptText} uploaded`}
                </div>
                <Button
                    variant="outline"
                    onClick={(e) => {
                        e.stopPropagation();
                        onResetUpload();
                    }}
                >
                    Change File
                </Button>
            </div>
        </div>
    );
};
