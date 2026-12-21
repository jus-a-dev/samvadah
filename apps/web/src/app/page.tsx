import Link from "next/link";
import { Page } from "@/components/site-header";
import { buttonClass } from "@/components/ui";

const EXAMPLE = [
  { speaker: "Interviewer", text: "How would you tell whether a fraud model is any good?" },
  {
    speaker: "You",
    text: "I'd check its accuracy on the test set.",
    note: "Accuracy hides rare cases, so the interviewer follows up on it.",
  },
  { speaker: "Interviewer", text: "Only 1 payment in 1,000 is fraud. What does accuracy tell you then?" },
  {
    speaker: "You",
    text: "Not much. Always saying “not fraud” scores 99.9%. I'd compare precision and recall, and weigh what a missed case costs.",
    note: "A strong answer with a reason, so the next question is harder.",
  },
  { speaker: "Interviewer", text: "How would you choose the threshold if those costs change every month?" },
];

const STEPS = [
  [
    "Before",
    "Choose a role, topics, length and difficulty. Add your resume or a job description to be asked about them.",
  ],
  ["During", "Speak or type your answers. You see each transcript and can correct it before it is sent."],
  ["After", "Get a report that scores each topic from 1 to 5 and quotes your own words as evidence. Save it as a PDF."],
];

export default function Home() {
  return (
    <Page>
      <div className="grid items-start gap-x-14 gap-y-12 lg:grid-cols-[minmax(0,5fr)_minmax(0,6fr)]">
        <section>
          <h1 className="text-[2.6rem] leading-[1.08] font-semibold tracking-tight sm:text-[3.4rem]">
            Practise the interview out loud
          </h1>
          <p className="mt-5 max-w-[46ch] text-lg text-pretty">
            Samvadah asks questions by voice, listens to your answers, and decides what to ask next from what you said.
          </p>
          <div className="mt-8 flex flex-wrap gap-3">
            <Link href="/new" className={buttonClass()}>
              Set up an interview
            </Link>
            <Link href="/history" className={buttonClass("secondary")}>
              Past interviews
            </Link>
          </div>
          <p className="mt-5 max-w-[46ch] text-muted">
            No account needed. Interviews belong to this browser, and you can delete them at any time.
          </p>
        </section>

        <section aria-labelledby="example">
          <h2 id="example" className="text-base font-medium text-muted">
            An example exchange
          </h2>
          <ol className="mt-4 grid gap-5">
            {EXAMPLE.map((line) => {
              const candidate = line.speaker === "You";
              return (
                <li key={line.text} className={candidate ? "pl-8 sm:pl-16" : "pr-8 sm:pr-16"}>
                  <div className={`border-l-4 pl-4 ${candidate ? "border-candidate" : "border-interviewer"}`}>
                    <p className="text-sm text-muted">{line.speaker}</p>
                    <p className="text-lg leading-snug text-pretty">{line.text}</p>
                  </div>
                  {line.note && <p className="mt-2 pl-5 text-muted">{line.note}</p>}
                </li>
              );
            })}
          </ol>
        </section>
      </div>

      <dl className="mt-20 grid gap-x-10 gap-y-8 border-t border-line pt-10 sm:grid-cols-3">
        {STEPS.map(([title, text]) => (
          <div key={title}>
            <dt className="text-xl font-semibold">{title}</dt>
            <dd className="mt-2 text-pretty text-muted">{text}</dd>
          </div>
        ))}
      </dl>
    </Page>
  );
}
