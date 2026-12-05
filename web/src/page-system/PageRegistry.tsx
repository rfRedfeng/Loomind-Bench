import { createContext, useContext } from 'react';
import type { PageEntry } from './types';
export const PageRegistry = createContext<PageEntry[]>([]);
export const usePageRegistry = () => useContext(PageRegistry);
