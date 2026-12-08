import { useSyncExternalStore } from 'react';
import type { Mutation, QueryClient } from '@tanstack/react-query';
import {
  copyDatasetPreparationOwner,
  DatasetPreparationApiError,
  registrationBody,
  registerPreparedDataset,
  type DatasetPreparationOwner,
  type DatasetPreparation,
  type DatasetRegistration,
  type DatasetRegistrationBody,
} from './dataset-preparation-api';

export const HISTORICAL_BACKTEST_WRITE_KEY = ['historical-backtest', 'write'] as const;
const FAMILY = 'backtest-dataset-command/v1';
const MAX_COMMANDS = 64;
type Variables = {
  owner: DatasetPreparationOwner;
  preview: DatasetPreparation;
  body: DatasetRegistrationBody;
};
type Context = { everUnknown: boolean };
type Command = Mutation<DatasetRegistration, Error, Variables, Context>;

export function datasetPreparationOwnerKey(release: DatasetPreparationOwner): string {
  const owner = copyDatasetPreparationOwner(release);
  return JSON.stringify([
    owner.id,
    owner.config_hash,
    owner.code_hash,
    owner.config.instrument_ids[0],
    owner.config.timing.delay_minutes,
  ]);
}
function commands(client: QueryClient): Command[] {
  return client
    .getMutationCache()
    .getAll()
    .filter((m) => m.options.meta?.contract === FAMILY) as Command[];
}
function commandFor(client: QueryClient, release: DatasetPreparationOwner) {
  const key = datasetPreparationOwnerKey(release);
  return commands(client).find((m) => m.options.meta?.owner === key);
}
function unconfirmed(command: Command): boolean {
  const context = command.options.meta?.commandContext as Context | undefined;
  const error = command.state.error;
  return (
    command.state.status === 'pending' ||
    (command.state.status === 'error' &&
      (context?.everUnknown === true ||
        !(error instanceof DatasetPreparationApiError) ||
        error.outcome === 'unknown'))
  );
}
export function hasUnconfirmedDatasetRegistration(client: QueryClient): boolean {
  return commands(client).some(unconfirmed);
}
function changed(client: QueryClient): string {
  return JSON.stringify(
    client
      .getMutationCache()
      .getAll()
      .filter((m) => {
        const key = m.options.mutationKey;
        return (
          key?.[0] === HISTORICAL_BACKTEST_WRITE_KEY[0] &&
          key?.[1] === HISTORICAL_BACKTEST_WRITE_KEY[1]
        );
      })
      .map((m) => [
        m.mutationId,
        m.state.status,
        m.state.submittedAt,
        m.state.failureCount,
        (m.options.meta?.commandContext as Context | undefined)?.everUnknown === true,
      ]),
  );
}
export function useDatasetCommandState(client: QueryClient, release: DatasetPreparationOwner) {
  useSyncExternalStore(
    (listener) => client.getMutationCache().subscribe(listener),
    () => changed(client),
    () => '',
  );
  const command = commandFor(client, release);
  return {
    command,
    unconfirmed: command ? unconfirmed(command) : false,
    globallyUnconfirmed: hasUnconfirmedDatasetRegistration(client),
  };
}
export function clearSettledDatasetCommand(client: QueryClient, release: DatasetPreparationOwner) {
  const command = commandFor(client, release);
  if (!command || unconfirmed(command)) return false;
  client.getMutationCache().remove(command);
  return true;
}
function execute(command: Command) {
  // Cache clearing/access withdrawal never cancels this submitted business write.
  // Its eventual state cannot recreate a mutation removed by the owning QueryClient.
  void command.execute(command.state.variables!).catch(() => {});
}
export function retryDatasetRegistration(client: QueryClient, release: DatasetPreparationOwner) {
  const command = commandFor(client, release);
  if (
    !command ||
    command.state.status !== 'error' ||
    !command.state.variables ||
    client.isMutating({ mutationKey: HISTORICAL_BACKTEST_WRITE_KEY }) > 0
  )
    return false;
  execute(command);
  return true;
}
export function startDatasetRegistration(
  client: QueryClient,
  release: DatasetPreparationOwner,
  preview: DatasetPreparation,
) {
  if (
    hasUnconfirmedDatasetRegistration(client) ||
    client.isMutating({ mutationKey: HISTORICAL_BACKTEST_WRITE_KEY }) > 0
  )
    return false;
  const owner = copyDatasetPreparationOwner(release),
    frozen = structuredClone(preview);
  const body = registrationBody(owner, frozen),
    ownerKey = datasetPreparationOwnerKey(owner);
  const existing = commandFor(client, owner);
  if (existing) client.getMutationCache().remove(existing);
  const all = commands(client);
  if (all.length >= MAX_COMMANDS) {
    for (const item of all) {
      if (!unconfirmed(item)) client.getMutationCache().remove(item);
      if (commands(client).length < MAX_COMMANDS) break;
    }
    if (commands(client).length >= MAX_COMMANDS) return false;
  }
  const context: Context = { everUnknown: false };
  const cache = client.getMutationCache();
  const command = cache.build<DatasetRegistration, Error, Variables, Context>(client, {
    mutationKey: [...HISTORICAL_BACKTEST_WRITE_KEY, 'dataset-registration', ownerKey],
    meta: { contract: FAMILY, owner: ownerKey, commandContext: context },
    retry: false,
    gcTime: Infinity,
    mutationFn: (variables) => registerPreparedDataset(variables.owner, variables.preview),
    onMutate: () => context,
    onError: (error) => {
      context.everUnknown ||=
        !(error instanceof DatasetPreparationApiError) || error.outcome === 'unknown';
    },
    onSuccess: () => {
      context.everUnknown = false;
      if (cache.getAll().some((item) => item.mutationId === command.mutationId))
        void client.invalidateQueries({
          queryKey: ['historical-backtest', 'datasets', owner.config.instrument_ids[0]],
          refetchType: 'none',
        });
    },
  });
  const variables: Variables = { owner, preview: frozen, body };
  void command.execute(variables).catch(() => {});
  return true;
}
