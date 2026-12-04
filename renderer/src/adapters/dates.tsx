// Dates and schedule families (@mantine/dates, @mantine/schedule): thin
// adapters that load the heavy implementation as a lazy chunk, so pages
// without date components never download it.
import { lazy, Suspense } from 'react';
import { Loader } from '@mantine/core';
import { registerAdapter, type AdapterProps } from '../runtime/node';

const Chunk = lazy(() => import('../dates/chunk'));

function Lazy(kind: 'dates' | 'schedule') {
  return (p: AdapterProps) => (
    <Suspense fallback={<Loader size="sm" data-dates-loading="" />}>
      <Chunk kind={kind} {...p} />
    </Suspense>
  );
}

registerAdapter('dates', Lazy('dates'));
registerAdapter('schedule', Lazy('schedule'));
