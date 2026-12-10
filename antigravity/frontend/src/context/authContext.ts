import { createContext } from "react";
import type { Account } from "../authApi";
export const AuthContext = createContext<{ user: Account; signOut: () => Promise<void> } | null>(null);
