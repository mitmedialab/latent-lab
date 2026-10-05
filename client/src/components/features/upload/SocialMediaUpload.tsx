import React, { useState, useEffect } from 'react';

import { UploadCSVArea } from './components/UploadCSVArea';
import { UploadHeader } from './components/UploadHeader';
import { ChangeFileUpload } from './components/ChangeFileUpload';
import { Button } from '@/components/ui/button';

import { SiNetflix } from "react-icons/si";
import { FaTiktok, FaYoutube } from "react-icons/fa";
import { BASE_URL } from '@/constants';


interface SocialMediaUploadProps {
  onSocialMediaFileDrop: (platform: 'tiktok' | 'youtube' | 'netflix') => (files: File[]) => void;
  onProceed: () => void;
  isLoading?: boolean;
}

const SocialMediaUpload = ({ onSocialMediaFileDrop, onProceed }: SocialMediaUploadProps) => {
  const [tiktokUploaded, setTiktokUploaded] = useState(false);
  const [youtubeUploaded, setYoutubeUploaded] = useState(false);
  const [netflixUploaded, setNetflixUploaded] = useState(false);

  const handleUpload = (platform: 'tiktok' | 'youtube' | 'netflix') => (files: File[]) => {
    onSocialMediaFileDrop(platform)(files);

    if (platform === 'tiktok') setTiktokUploaded(true);
    if (platform === 'youtube') setYoutubeUploaded(true);
    if (platform === 'netflix') setNetflixUploaded(true);
  };

  // const [percent, setPercent] = useState(0);
  // const [message, setMessage] = useState("Waiting for progress...");

  // useEffect(() => {
  //   const eventSource = new EventSource(`${BASE_URL}/events`);
  //   eventSource.onmessage = (event) => {
  //     const data = JSON.parse(event.data);
  //     console.log("📡 Event received:", data);
  //     setPercent(data.percent);
  //     setMessage(data.message);
  //   };
  //   return () => eventSource.close();
  // }, []);

  return (
    <div className="flex flex-col">
      <UploadHeader
        icon="mirror"
        title="Upload Social Media Data"
        subtitle="Provide social media history for reflection"
      />

      <div className="border-[1.5px] border-custom-gray-300 border-solid my-4" />
      <div className="flex flex-row gap-6 px-4 pb-12">
        <div className="flex-1 flex flex-col items-center gap-4">
          <div className="text-white font-bold">TikTok</div>
          <FaTiktok className="text-white w-12 h-12"/>
          {tiktokUploaded ? (
            <ChangeFileUpload
              acceptText="JSON"
              accept={{
                'text/json': ['.json']
              }}
              onDrop={handleUpload('tiktok')} 
              onResetUpload={() => setTiktokUploaded(false)}/>
          ) : (
            <UploadCSVArea
              acceptText="JSON"
              accept={{
                'text/json': ['.json']
              }}
              onDrop={handleUpload('tiktok')}
            />
          )}
        </div>
        <div className="flex-1 flex flex-col items-center gap-4">
          <div className="text-white font-bold">YouTube</div>
          <FaYoutube className="text-white w-12 h-12"/>
          {youtubeUploaded ? (
            <ChangeFileUpload
              acceptText="HTML"
              accept={{
                'text/html': ['.html']
              }}
              onDrop={handleUpload('youtube')} 
              onResetUpload={() => setYoutubeUploaded(false)}/>
          ) : (
            <UploadCSVArea
              acceptText="HTML"
              accept={{
                'text/html': ['.html']
              }}
              onDrop={handleUpload('youtube')}
            />
          )}
        </div>
        <div className="flex-1 flex flex-col items-center gap-4">
          <div className="text-white font-bold">Netflix</div>
          <SiNetflix className="text-white w-12 h-12"/>
          {netflixUploaded ? (
            <ChangeFileUpload
              acceptText="CSV"
              accept={{
                'text/csv': ['.csv']
              }}
              onDrop={handleUpload('netflix')} 
              onResetUpload={() => setNetflixUploaded(false)}/>
          ) : (
            <UploadCSVArea
              acceptText="CSV"
              accept={{
                'text/csv': ['.csv']
              }}
              onDrop={handleUpload('netflix')}
            />
          )}
        </div>
      </div>
      <div className="flex mx-auto mb-6">
        {tiktokUploaded || youtubeUploaded || netflixUploaded ?
          <Button type="submit" onClick={onProceed}>Proceed</Button>
        :
          <Button variant="secondary" disabled type="submit">Proceed</Button>
        }

      </div>

      {/* <div className="p-4 max-w-xl mx-auto">
        <div className="w-full bg-gray-200 rounded-full h-6">
          <div
            className="bg-blue-600 h-6 rounded-full transition-all duration-300"
            style={{ width: `${percent}%` }}
          ></div>
        </div>
        <p className="text-center mt-2 text-white">{message}</p>
      </div> */}

    </div>
  );
};

export default SocialMediaUpload;