SELECT r.id FROM search JOIN records r ON r.id=search.rowid WHERE search MATCH ?1 AND r.duration>=?2 ORDER BY r.id LIMIT 50 OFFSET ?3
