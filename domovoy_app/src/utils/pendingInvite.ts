// An invite link opened while logged out, so that logging in by email link
// (or registering, then logging in) comes back to it. Best-effort, like the
// other storage helpers.

const KEY = 'domovoy-pending-invite'

export function rememberInvite(token: string): void {
  try {
    window.localStorage.setItem(KEY, token)
  } catch {
    // Storage unavailable: they can open the link again after logging in.
  }
}

/** The path of the remembered invite, if any, forgetting it. */
export function takePendingInvitePath(): string | null {
  try {
    const token = window.localStorage.getItem(KEY)
    window.localStorage.removeItem(KEY)
    return token ? `/join/${token}` : null
  } catch {
    return null
  }
}
