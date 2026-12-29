export type Limit = string[] | null | undefined
type Cut = { audience?: Limit }

// A missing limit inherits the dossier, while an empty list excludes every player.
export function sameLimit(left: Limit, right: Limit) {
  if (left == null || right == null) return left == null && right == null
  const ids = new Set(left)
  return ids.size === new Set(right).size && right.every(id => ids.has(id))
}

export function limitChanges(ids: string[], cuts: Record<string, Cut>, limit: Limit) {
  const changed = ids.filter(id => !sameLimit(cuts[id]?.audience, limit))
  const wider = changed.filter(id => {
    const prior = cuts[id]?.audience
    return prior != null && (limit == null || limit.some(person => !prior.includes(person)))
  })
  return { changed, wider }
}
