"use client";

import { useCallback, useEffect, useState } from "react";
import { messageOf } from "./api";

interface Resource<T> {
  data: T | null;
  error: string | null;
  reload: () => void;
  replace: (data: T) => void;
}

/** Load something when the component mounts. `load` must be stable, so wrap it in useCallback. */
export function useResource<T>(load: () => Promise<T>): Resource<T> {
  const [state, setState] = useState<{ data: T | null; error: string | null }>({ data: null, error: null });
  const [attempt, setAttempt] = useState(0);

  useEffect(() => {
    let current = true;
    load().then(
      (data) => current && setState({ data, error: null }),
      (error: unknown) => current && setState({ data: null, error: messageOf(error) }),
    );
    return () => {
      current = false;
    };
  }, [load, attempt]);

  const reload = useCallback(() => {
    setState({ data: null, error: null });
    setAttempt((value) => value + 1);
  }, []);
  const replace = useCallback((data: T) => setState({ data, error: null }), []);
  return { ...state, reload, replace };
}
