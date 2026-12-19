import { data, type LoaderFunctionArgs, useLoaderData } from 'react-router';
import type { ChannelBootstrap, PublicSession, PublicStream } from '@contracts/p1';
import type { P2WatchScreen } from '@contracts/p2';

import {
  gatewayConfigured,
  serverGatewayGet,
  serverGet,
  serverStreamGet,
  UpstreamError,
} from '@/src/server/api.server';
import { WatchRoute } from '@/src/shell/routes/WatchRoute';
import { sessionMatches, snapshotFromScreen } from '@/src/shell/routes/watchSnapshot';

// Stream and session are read separately; a rotation between the reads must not render a mismatched
// pair (the player would start HLS for another session). Both the Gateway and direct paths check it.
function assertConsistent(
  streamId: string | undefined,
  stream: PublicStream,
  session: PublicSession | null,
) {
  if (stream.streamId !== streamId || !sessionMatches(stream, session))
    throw new UpstreamError(503);
}

export async function loader({ request, params }: LoaderFunctionArgs) {
  // Bound the complete screen read, including dependent session/channel reads.
  const bounded = new Request(request, {
    signal: AbortSignal.any([request.signal, AbortSignal.timeout(3000)]),
  });
  try {
    if (gatewayConfigured()) {
      const screen = await serverGatewayGet<P2WatchScreen>(
        bounded,
        `/api/screens/watch/${encodeURIComponent(params.streamId ?? '')}`,
      );
      assertConsistent(params.streamId, screen.stream, screen.session);
      const initial = snapshotFromScreen(screen);
      return { initial, channel: initial.channel ?? null, gateway: true };
    }
    const stream = await serverStreamGet<PublicStream>(
      bounded,
      `/api/streams/${encodeURIComponent(params.streamId ?? '')}`,
    );
    if (stream.streamId !== params.streamId) throw new UpstreamError(503);
    const [session, channel] = await Promise.all([
      stream.sessionId
        ? serverStreamGet<PublicSession>(
            bounded,
            `/api/streams/sessions/${encodeURIComponent(stream.sessionId)}`,
          ).catch(() => {
            throw new UpstreamError(503);
          })
        : Promise.resolve(null),
      serverGet<ChannelBootstrap>(
        bounded,
        `/api/channels/${encodeURIComponent(stream.channelId)}`,
      ).catch((error: unknown) => {
        if (error instanceof UpstreamError && error.status === 404) throw error;
        return null;
      }),
    ]);
    assertConsistent(params.streamId, stream, session);
    return { initial: { stream, session }, channel, gateway: false };
  } catch (error) {
    const status = error instanceof UpstreamError && error.status === 404 ? 404 : 503;
    // eslint-disable-next-line @typescript-eslint/only-throw-error
    throw data(null, { status });
  }
}

export function headers() {
  return { 'Cache-Control': 'no-store, private' };
}

// The initial HTML contains live metadata. HLS, quality discovery, WS and leases start in effects.
export default function Watch() {
  const { initial, channel, gateway } = useLoaderData<typeof loader>();
  return (
    <WatchRoute
      key={initial.stream.streamId}
      initial={initial}
      initialChannel={channel}
      gateway={gateway}
    />
  );
}
