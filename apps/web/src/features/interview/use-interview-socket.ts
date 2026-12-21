"use client";

import { useCallback, useEffect, useReducer, useRef } from "react";
import { socketUrl } from "@/lib/api";
import type { AnswerMode } from "@/lib/preferences";
import { type ClientMessage, initialState, reduce, type ServerEvent } from "./live-state";

const REFUSED = [4403, 4404];
const MAX_RETRY_DELAY = 10_000;

/** The live connection. It reconnects by itself, and the server then sends the full state again. */
export function useInterviewSocket(id: string, mode: AnswerMode) {
  const [state, dispatch] = useReducer(reduce, mode, initialState);
  const socket = useRef<WebSocket | null>(null);

  useEffect(() => {
    let stopped = false;
    let attempt = 0;
    let timer: ReturnType<typeof setTimeout> | undefined;

    const open = () => {
      const connection = new WebSocket(socketUrl(id));
      socket.current = connection;
      connection.onmessage = ({ data }: MessageEvent<string>) => {
        attempt = 0;
        dispatch(JSON.parse(data) as ServerEvent);
      };
      connection.onclose = ({ code }) => {
        if (stopped) return;
        const refused = REFUSED.includes(code);
        dispatch({ type: "disconnected", refused });
        if (!refused) timer = setTimeout(open, Math.min(MAX_RETRY_DELAY, 500 * 2 ** attempt++));
      };
    };
    open();
    return () => {
      stopped = true;
      clearTimeout(timer);
      socket.current?.close();
    };
  }, [id]);

  const send = useCallback((message: ClientMessage) => {
    if (socket.current?.readyState === WebSocket.OPEN) socket.current.send(JSON.stringify(message));
  }, []);
  const sendAudio = useCallback((pcm: ArrayBuffer) => {
    if (socket.current?.readyState === WebSocket.OPEN) socket.current.send(pcm);
  }, []);

  return { state, dispatch, send, sendAudio };
}
