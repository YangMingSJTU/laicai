/** A document-local editor lease. It never stores a form, fact, or permission. */
export type DraftLeaveController = {
  owner: string;
  name: string;
  dirty: boolean;
  busy: boolean;
  canSave: boolean;
  save: (willContinue: () => boolean) => Promise<boolean>;
};

export type RegisterDraftLeaveGuard = (controller: DraftLeaveController) => () => void;
