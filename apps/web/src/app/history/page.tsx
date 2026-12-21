import type { Metadata } from "next";
import { Page } from "@/components/site-header";
import { History } from "@/features/report/history";

export const metadata: Metadata = { title: "Your interviews" };

export default function HistoryPage() {
  return (
    <Page>
      <h1 className="text-3xl">Your interviews</h1>
      <History />
    </Page>
  );
}
