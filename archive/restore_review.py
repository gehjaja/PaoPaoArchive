"""Compare validated, migrated backups without returning story content to the UI."""
import hashlib
import json


def restore_guard(path, incoming):
    # Called under Store.lock. The database uses SQLite's rollback journal.
    # Stream large libraries and bind the preview to both sides of the restore.
    digest = hashlib.sha256(incoming)
    with path.open('rb') as current:
        while block := current.read(1024 * 1024):
            digest.update(block)
    return digest.hexdigest()


def _counts(old, new):
    return dict(added=len(new.keys() - old.keys()), removed=len(old.keys() - new.keys()),
                changed=sum(old[key] != new[key] for key in old.keys() & new.keys()))


def _rules(db):
    from .screening import Edits
    from .store import DOSSIER_REVIEWS
    limits, grants, reviews = {}, {}, {}
    for module, raw in db.execute('SELECT module,edits FROM screenings'):
        edits = Edits.model_validate_json(raw)
        for sid in edits.unlocked:
            grants['unlocked', module, sid] = True
        for frame, cut in edits.cuts.items():
            if cut.audience is not None:
                # A legacy frame can be present in multiple modules. Never
                # replace the stricter restriction with an arbitrary last row.
                readers = frozenset(cut.audience)
                limits[frame] = limits.get(frame, readers) & readers
            for reader in cut.share:
                grants['media', frame, reader] = (cut.background, cut.music, cut.ambience)
    for sid, raw in db.execute("SELECT id,document FROM sessions WHERE json_type(document,'$._dossier_reviews')='object'"):
        for item, review in json.loads(raw)[DOSSIER_REVIEWS].items():
            reviews[sid, item] = (frozenset(review['investigators']), review.get('excerpt', ''))
    return limits, grants, reviews


def compare(local, backup, guard):
    diff = {'guard': guard}
    for table, key, field in (
        ('sessions', 'id', 'document'), ('investigators', 'id', 'profile'),
        ('portrait_versions', 'id', 'created'), ('life_profiles', 'investigator', 'data'),
        ('screenings', 'module', 'edits'),
    ):
        query = f'SELECT {key},{field} FROM {table}'
        # Avoid keeping two complete collections of session documents resident.
        def index(db):
            return {k: hashlib.sha256(v.encode()).digest() for k, v in db.execute(query)}
        diff[table] = _counts(index(local), index(backup))
    limits, grants, reviews = _rules(local)
    after, granted, reviewed = _rules(backup)
    diff.update(limits=_counts(limits, after), grants=_counts(grants, granted),
                reviews=_counts(reviews, reviewed))
    # Removing a manual rule can expose a previously hidden line via automatic
    # inference. These are conservative warnings, not a list of public secrets.
    remaining = {sid for sid, in backup.execute('SELECT id FROM sessions')}
    diff['privacy'] = dict(
        wider_limits=sum(key not in after or not after[key] <= readers
                         for key, readers in limits.items()),
        wider_reviews=sum(key[0] in remaining and (
            key not in reviewed or not reviewed[key][0] <= readers
            or bool(reviewed[key][0] and excerpt != reviewed[key][1]))
            for key, (readers, excerpt) in reviews.items()),
    )
    return diff
