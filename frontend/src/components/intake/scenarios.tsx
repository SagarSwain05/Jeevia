"use client";

import { useEffect, useState } from "react";
import {
  Baby, Bandage, BatteryLow, Brain, Bug, ClipboardList, HandHeart, Droplet, Ear, FlaskConical, Gauge, HeartCrack, Shield, Smile, Soup, Sparkles, Stethoscope,
  Thermometer, Wind,
} from "lucide-react";
import { api } from "@/lib/api";
import { cx } from "@/components/ui";
import type { IntakeAnswer, Localized, PatientCategory, Scenario, ScenarioQuestion } from "@/lib/types";

const CACHE = "jeevia.scenarios.v2";

const ICONS: Record<string, React.ReactNode> = {
  thermometer: <Thermometer />, wind: <Wind />, lungs: <Wind />, heart: <HeartCrack />, stomach: <Soup />, sparkles: <Sparkles />, bandage: <Bandage />,
  brain: <Brain />, battery: <BatteryLow />, droplet: <Droplet />, gauge: <Gauge />, baby: <Baby />, child: <Smile />, ear: <Ear />, flask: <FlaskConical />,
  shield: <Shield />, clipboard: <ClipboardList />, bug: <Bug />, heart_hand: <HandHeart />,
};

/** Text in the patient's language when the catalog has it (en / hi / or), otherwise English. */
export function loc(x: Localized, lang: string): string {
  return (x as Record<string, string | undefined>)[lang] || x.en;
}

/** The scenario catalog from the API, cached on the device so offline kiosks still have it. */
export function useScenarios(): Scenario[] | null {
  const [list, setList] = useState<Scenario[] | null>(() => {
    try {
      const raw = typeof window !== "undefined" ? localStorage.getItem(CACHE) : null;
      return raw ? (JSON.parse(raw) as Scenario[]) : null;
    } catch {
      return null;
    }
  });
  useEffect(() => {
    let live = true;
    api.scenarios().then(
      (s) => {
        if (!live || !s.length) return;
        setList(s);
        try {
          localStorage.setItem(CACHE, JSON.stringify(s));
        } catch {
          /* storage full or blocked — keep in memory */
        }
      },
      () => {},
    );
    return () => {
      live = false;
    };
  }, []);
  return list;
}

export function fits(s: Scenario, age: number, sex: string | null | undefined): boolean {
  if (s.ages && (age < s.ages[0] || age > s.ages[1])) return false;
  if (s.sex && sex && sex !== s.sex) return false;
  return true;
}

/** Visit type from the chosen scenarios: pregnancy → maternal; diabetes / BP / serious illness → chronic. */
export function categoryFor(chosen: Scenario[]): { category: PatientCategory; condition: string | null } {
  const mat = chosen.find((s) => s.category === "maternal");
  if (mat) return { category: "maternal", condition: null };
  const chr = chosen.find((s) => s.category === "chronic");
  if (chr) return { category: "chronic", condition: chr.condition ?? chr.label.en };
  return { category: "normal", condition: null };
}

/** Questions of every chosen scenario, merged (a question shared by two scenarios is asked once). */
export function mergedQuestions(chosen: Scenario[]): ScenarioQuestion[] {
  const seen = new Set<string>();
  const out: ScenarioQuestion[] = [];
  for (const s of chosen)
    for (const q of s.questions) {
      if (seen.has(q.qid)) continue;
      seen.add(q.qid);
      out.push(q);
    }
  return out;
}

export function isComplex(chosen: Scenario[], answers: Record<string, IntakeAnswer>): boolean {
  if (chosen.some((s) => s.high_complexity)) return true;
  return chosen.some((s) => s.questions.some((q) => q.options.some((o) => o.complex && answers[q.qid]?.answer === o.en)));
}

/** Big tiles; more than one can be chosen ("fever" + "cough" …). */
export function ScenarioPicker({ list, value, onChange, lang, age, sex }: { list: Scenario[]; value: string[]; onChange: (keys: string[]) => void; lang: string; age: number; sex?: string | null }) {
  return (
    <div className="grid grid-cols-2 gap-2 sm:grid-cols-3">
      {list.filter((s) => fits(s, age, sex)).map((s) => {
        const on = value.includes(s.key);
        return (
          <button
            key={s.key}
            type="button"
            aria-pressed={on}
            onClick={() => onChange(on ? value.filter((k) => k !== s.key) : [...value, s.key])}
            className={cx(
              "flex min-h-24 flex-col items-center justify-center gap-1.5 rounded-2xl border-2 px-2 py-3 text-center transition-colors iconmode:min-h-32",
              on ? "border-teal-600 bg-teal-50 text-teal-800" : "border-line bg-white text-ink-2 hover:border-teal-200",
            )}
          >
            <span className="[&>svg]:size-8 iconmode:[&>svg]:size-12">{ICONS[s.icon] ?? <Stethoscope />}</span>
            <span className="text-sm leading-tight font-semibold">{loc(s.label, lang)}</span>
          </button>
        );
      })}
    </div>
  );
}
