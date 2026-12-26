import { createContext, type ReactNode, useContext } from "react";
import { I18nProvider } from "react-aria-components";
import { en, type Words } from "./en";
import { ru } from "./ru";

export type Language = "en" | "ru";
const LANGUAGES: Record<Language, Words> = { en, ru };
const Current = createContext<Words>(en);

export const LanguageProvider = ({ language, children }: { language: Language; children: ReactNode }) => (
  <I18nProvider locale={language}><Current.Provider value={LANGUAGES[language]}>{children}</Current.Provider></I18nProvider>
);
export const useWords = () => useContext(Current);
