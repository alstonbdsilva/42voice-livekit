"use client";

import { createContext, type ReactNode, useCallback, useContext, useMemo, useRef } from "react";

import type { LeadSource } from "@/components/lead-forms/leadFieldOptions";

interface LeadFormsContextValue {
  openHireExpert: (source: LeadSource) => void;
  openEnterprise: (source: LeadSource, prefill?: { company?: string }) => void;
  hasOpenedHireRef: React.MutableRefObject<boolean>;
}

const LeadFormsContext = createContext<LeadFormsContextValue | null>(null);

export function LeadFormsProvider({ children }: { children: ReactNode }) {
  const hasOpenedHireRef = useRef(false);

  const openHireExpert = useCallback((_source: LeadSource) => {
    hasOpenedHireRef.current = true;
  }, []);

  const openEnterprise = useCallback((_source: LeadSource, _prefill?: { company?: string }) => {}, []);

  const value = useMemo(
    () => ({ openHireExpert, openEnterprise, hasOpenedHireRef }),
    [openHireExpert, openEnterprise],
  );

  return (
    <LeadFormsContext.Provider value={value}>
      {children}
    </LeadFormsContext.Provider>
  );
}

export function useLeadForms(): LeadFormsContextValue {
  const ctx = useContext(LeadFormsContext);
  if (!ctx) throw new Error("useLeadForms must be used within a LeadFormsProvider");
  return ctx;
}
