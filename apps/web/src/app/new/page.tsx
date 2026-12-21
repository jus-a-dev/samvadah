import type { Metadata } from "next";
import { Page } from "@/components/site-header";
import { SetupForm } from "@/features/setup/setup-form";

export const metadata: Metadata = { title: "New interview" };

export default function NewInterview() {
  return (
    <Page narrow>
      <h1 className="text-3xl">Set up your interview</h1>
      <SetupForm />
    </Page>
  );
}
