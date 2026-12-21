"use client";

import { useEffect } from "react";
import { Page } from "@/components/site-header";
import { Button } from "@/components/ui";

export default function ErrorPage({ error, reset }: { error: Error; reset: () => void }) {
  useEffect(() => console.error(error), [error]);
  return (
    <Page narrow>
      <h1 className="text-3xl">This page stopped working</h1>
      <p className="mt-3 mb-6 text-muted">Your interview is saved on the server, so nothing is lost.</p>
      <Button onClick={reset}>Reload this page</Button>
    </Page>
  );
}
