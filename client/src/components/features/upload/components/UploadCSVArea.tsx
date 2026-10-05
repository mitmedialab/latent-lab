import classNames from 'classnames';
import { useDropzone, DropzoneOptions } from 'react-dropzone';

import { Button } from '@/components/ui/button';
import { Icon } from '@/components/ui/icons';

interface UploadCSVAreaProps extends DropzoneOptions {
  acceptText: string;
  isLoading?: boolean;
}

export const UploadCSVArea = ({
  acceptText,
  ...dropzoneProps
}: UploadCSVAreaProps) => {
  const { getRootProps, getInputProps, isDragActive } = useDropzone({...dropzoneProps, maxFiles: 1});

  return (
    <div
      {...getRootProps()}
      className={classNames(
        'border-2 border-dashed border-custom-gray-200 rounded-lg py-12 text-center cursor-pointer hover:border-gray-300 transition-colors',
        {
          'bg-custom-blue-400': isDragActive,
        }
      )}
    >
      <input {...getInputProps()} />
      <div className="flex flex-col items-center min-h-[165px] justify-center pr-2 pl-2">
        <Icon name="upload" size={32} className="text-white" />
        <p className="text-white mt-6 mb-2">
          {isDragActive
            ? 'Drop the file here'
            : 'Choose a file or drag & drop it here'}
        </p>
        {!isDragActive && (
          <>
            <p className="text-custom-gray-200 text-sm mb-4">{acceptText}</p>
            <Button variant="outline">Browse Files</Button>
          </>
        )}
      </div>
    </div>
  );
};
