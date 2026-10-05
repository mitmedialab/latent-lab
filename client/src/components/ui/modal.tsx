import classNames from 'classnames';
import { useEffect } from 'react';

import { useModal } from '@/contexts/ModalContext';

import { Icon } from './icons';

interface ModalProps {
  title?: string;
  children: React.ReactNode;
  onClose: () => void;
  modalId: string;
  className?: string;
}

export function Modal({
  title,
  children,
  onClose,
  modalId,
  className,
}: ModalProps) {
  const { pushModal, popModal, isTopModal } = useModal();

  useEffect(() => {
    pushModal(modalId);
    return () => popModal(modalId);
  }, []);

  useEffect(() => {
    const handleEscape = (e: KeyboardEvent) => {
      if (e.key === 'Escape' && isTopModal(modalId)) {
        onClose();
      }
    };

    document.addEventListener('keydown', handleEscape);
    return () => document.removeEventListener('keydown', handleEscape);
  }, [onClose, modalId, isTopModal]);

  return (
    <div className="fixed inset-0 z-[100] flex items-center justify-center">
      <div className="absolute inset-0 bg-black/50" onClick={onClose} />
      <div
        className={classNames(
          'relative bg-white rounded-lg shadow-xl p-6 w-[900px]',
          className
        )}
      >
        <div className="flex justify-between items-center mb-1">
          {title && (
            <h1 className="text-[32px] leading-tight font-semibold normal-case text-black h-auto p-0 m-0">
              {title}
            </h1>
          )}
          <button
            onClick={onClose}
            className="text-custom-gray-500 hover:text-custom-gray-700 self-start ml-auto m-0 p-0 bg-transparent shrink-0"
          >
            <Icon name="close" size={12} />
          </button>
        </div>
        {children}
      </div>
    </div>
  );
}
