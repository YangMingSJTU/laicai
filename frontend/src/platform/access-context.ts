import { createContext } from 'react';
import type { AccessRegistration } from './access-api';

export const AccessContext = createContext<{
  logout: () => void;
  registration: AccessRegistration | null;
} | null>(null);
