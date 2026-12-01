"use client";

import React, { createContext, ReactNode, useContext, useEffect, useState } from "react";

export interface HeaderData {
  title?: ReactNode;
  subtitle?: ReactNode;
  actions?: ReactNode;
  customHeader?: ReactNode;
}

interface HeaderContextType {
  headerData: HeaderData | null;
  setHeaderData: (data: HeaderData | null) => void;
}

const HeaderContext = createContext<HeaderContextType | undefined>(undefined);

export function HeaderProvider({ children }: { children: ReactNode }) {
  const [headerData, setHeaderData] = useState<HeaderData | null>(null);
  return (
    <HeaderContext.Provider value={{ headerData, setHeaderData }}>
      {children}
    </HeaderContext.Provider>
  );
}

export function useHeader() {
  const context = useContext(HeaderContext);
  if (!context) {
    return {
      headerData: null,
      setHeaderData: () => {},
    };
  }
  return context;
}

interface PageHeaderProps {
  title?: ReactNode;
  subtitle?: ReactNode;
  actions?: ReactNode;
  customHeader?: ReactNode;
}

export function PageHeader({ title, subtitle, actions, customHeader }: PageHeaderProps) {
  const { setHeaderData } = useHeader();

  useEffect(() => {
    setHeaderData({ title, subtitle, actions, customHeader });
    return () => {
      setHeaderData(null);
    };
  }, [title, subtitle, actions, customHeader, setHeaderData]);

  return null;
}
