import { useEffect, useState } from 'react';

interface TextPreviewProps {
  rawFile: File;
}

export function TextPreview({ rawFile }: TextPreviewProps) {
  const [fileContent, setFileContent] = useState<string>('');

  useEffect(() => {
    const readFile = async () => {
      try {
        const content = await rawFile.text();
        setFileContent(content);
      } catch (error) {
        console.error('Error reading file:', error);
        setFileContent('Error reading file content');
      }
    };

    readFile();
  }, [rawFile]);

  return (
    <div className="h-full overflow-y-auto bg-[#F9FAFB] p-4">
      <pre className="p-0 m-0 font-mono text-sm text-custom-gray-900 whitespace-pre-wrap break-words">
        {fileContent}
      </pre>
    </div>
  );
}
