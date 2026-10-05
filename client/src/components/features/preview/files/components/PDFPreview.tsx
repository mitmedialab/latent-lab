import { useEffect, useState } from 'react';

interface PDFPreviewProps {
  rawFile: File;
}

export function PDFPreview({ rawFile }: PDFPreviewProps) {
  const [objectUrl, setObjectUrl] = useState<string>('');

  useEffect(() => {
    const url = URL.createObjectURL(rawFile);
    setObjectUrl(url);

    return () => {
      URL.revokeObjectURL(url);
    };
  }, [rawFile]);

  return (
    <div className="h-full w-full">
      <div className="relative h-full w-full box-border">
        <iframe
          src={`${objectUrl}#view=FitH&toolbar=0&navpanes=0`}
          className="h-full w-full z-0"
        />
        <div className="border-solid absolute inset-0 pointer-events-none box-border border-white z-10 border-[6px]" />
      </div>
    </div>
  );
}
