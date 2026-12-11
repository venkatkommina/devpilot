"use client";

import { createContext, useContext, useMemo, useState, type ReactNode } from "react";
import { loadAccessKey, saveAccessKey } from "@/lib/access-key";
import { createApi, type Api } from "@/lib/api";
import { AccessGate } from "./access-gate";

export const ApiContext = createContext<Api | null>(null);

export function useApi(): Api {
  const api = useContext(ApiContext);
  if (!api) throw new Error("useApi must be used inside Providers");
  return api;
}

export function Providers({ children }: { children: ReactNode }) {
  const [rejected, setRejected] = useState<{ hadKey: boolean } | null>(null);
  const [epoch, setEpoch] = useState(0);
  const api = useMemo(
    () =>
      createApi({
        getKey: loadAccessKey,
        onInvalidKey: () => setRejected({ hadKey: loadAccessKey() !== null }),
      }),
    [],
  );

  if (rejected) {
    return (
      <AccessGate
        rejected={rejected.hadKey}
        onSubmit={(key) => {
          saveAccessKey(key);
          setRejected(null);
          setEpoch((value) => value + 1);
        }}
      />
    );
  }
  return (
    <ApiContext value={api}>
      <div key={epoch} className="flex flex-1 flex-col">
        {children}
      </div>
    </ApiContext>
  );
}
