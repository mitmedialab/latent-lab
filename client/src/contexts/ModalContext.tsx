'use client';

import { createContext, useContext, useState } from 'react';

interface ModalContextType {
  modalStack: string[];
  pushModal: (id: string) => void;
  popModal: (id: string) => void;
  isTopModal: (id: string) => boolean;
}

const ModalContext = createContext<ModalContextType | undefined>(undefined);

export function ModalProvider({ children }: { children: React.ReactNode }) {
  const [modalStack, setModalStack] = useState<string[]>([]);

  const pushModal = (id: string) => {
    setModalStack((prev) => [...prev, id]);
  };

  const popModal = (id: string) => {
    setModalStack((prev) => prev.filter((modalId) => modalId !== id));
  };

  const isTopModal = (id: string) => {
    return modalStack[modalStack.length - 1] === id;
  };

  return (
    <ModalContext.Provider
      value={{ modalStack, pushModal, popModal, isTopModal }}
    >
      {children}
    </ModalContext.Provider>
  );
}

export function useModal() {
  const context = useContext(ModalContext);
  if (!context) {
    throw new Error('useModal must be used within a ModalProvider');
  }
  return context;
}
