import type { Dispatch, SetStateAction } from 'react';
import type { NewMonitorRule } from './monitor-api';

/** Unsubmitted user inputs only, keyed by mode and instrument; never quotes or commands. */
export type MonitorDrafts = Record<string, Omit<NewMonitorRule, 'instrument_id'>>;
export type MonitorDraftOwner = {
  drafts: MonitorDrafts;
  setDrafts: Dispatch<SetStateAction<MonitorDrafts>>;
};
