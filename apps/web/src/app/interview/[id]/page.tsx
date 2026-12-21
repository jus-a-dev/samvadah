import type { Metadata } from "next";
import { LiveInterview } from "@/features/interview/live-interview";

export const metadata: Metadata = { title: "Interview in progress" };

export default async function InterviewPage({ params }: PageProps<"/interview/[id]">) {
  const { id } = await params;
  return <LiveInterview id={id} />;
}
