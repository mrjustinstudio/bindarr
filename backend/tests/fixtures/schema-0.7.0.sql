-- A Bindarr 0.7.0 database (commit 2a4b39a): its schema plus a few rows.
-- Made by creating a fresh 0.7.0 install; used by test_migrations.py.
BEGIN TRANSACTION;
CREATE TABLE authors (
	id INTEGER NOT NULL, 
	name VARCHAR(255) NOT NULL, 
	foreign_id VARCHAR(128), 
	metadata_provider VARCHAR(64), 
	monitored BOOLEAN NOT NULL, 
	created_at DATETIME DEFAULT CURRENT_TIMESTAMP NOT NULL, 
	last_refreshed_at DATETIME, 
	last_refresh_added INTEGER, 
	quality_overrides TEXT, 
	PRIMARY KEY (id)
);
INSERT INTO "authors" VALUES(1,'Test Author',NULL,NULL,0,'2026-12-28 02:38:35',NULL,NULL,NULL);
CREATE TABLE blocklist (
	id INTEGER NOT NULL, 
	book_id INTEGER NOT NULL, 
	format VARCHAR(9) NOT NULL, 
	release_title VARCHAR(512) NOT NULL, 
	indexer VARCHAR(64), 
	reason TEXT, 
	created_at DATETIME DEFAULT CURRENT_TIMESTAMP NOT NULL, 
	PRIMARY KEY (id), 
	FOREIGN KEY(book_id) REFERENCES books (id)
);
CREATE TABLE books (
	id INTEGER NOT NULL, 
	title VARCHAR(512) NOT NULL, 
	author_id INTEGER NOT NULL, 
	series_id INTEGER, 
	series_position DOUBLE, 
	foreign_id VARCHAR(128), 
	metadata_provider VARCHAR(64), 
	isbn13 VARCHAR(13), 
	cover_url VARCHAR(1024), 
	description TEXT, 
	published_date DATE, 
	publisher VARCHAR(255), 
	language VARCHAR(8), 
	page_count INTEGER, 
	monitored BOOLEAN NOT NULL, 
	field_locks TEXT, 
	want_ebook BOOLEAN NOT NULL, 
	want_audiobook BOOLEAN NOT NULL, 
	want_comic BOOLEAN NOT NULL, 
	want_magazine BOOLEAN NOT NULL, 
	status VARCHAR(11) NOT NULL, 
	created_at DATETIME DEFAULT CURRENT_TIMESTAMP NOT NULL, 
	PRIMARY KEY (id), 
	CONSTRAINT uq_book_foreign UNIQUE (foreign_id, metadata_provider), 
	FOREIGN KEY(author_id) REFERENCES authors (id), 
	FOREIGN KEY(series_id) REFERENCES series (id)
);
INSERT INTO "books" VALUES(1,'Test Book',1,NULL,NULL,NULL,NULL,NULL,NULL,NULL,NULL,NULL,NULL,NULL,1,NULL,1,0,0,0,'WANTED','2026-12-28 02:38:35');
CREATE TABLE editions (
	id INTEGER NOT NULL, 
	book_id INTEGER NOT NULL, 
	format VARCHAR(9) NOT NULL, 
	file_path VARCHAR(1024), 
	quality VARCHAR(64), 
	source VARCHAR(128), 
	size_bytes INTEGER, 
	download_client VARCHAR(64), 
	downloaded_at DATETIME, 
	PRIMARY KEY (id), 
	FOREIGN KEY(book_id) REFERENCES books (id)
);
CREATE TABLE grabs (
	id INTEGER NOT NULL, 
	book_id INTEGER NOT NULL, 
	release_title VARCHAR(512) NOT NULL, 
	info_hash VARCHAR(64), 
	indexer VARCHAR(64), 
	download_client VARCHAR(64), 
	format VARCHAR(9) NOT NULL, 
	status VARCHAR(9) NOT NULL, 
	error TEXT, 
	created_at DATETIME DEFAULT CURRENT_TIMESTAMP NOT NULL, 
	imported_at DATETIME, 
	private BOOLEAN, 
	progress_seen DOUBLE, 
	progress_changed_at DATETIME, 
	removed_from_client_at DATETIME, 
	PRIMARY KEY (id), 
	FOREIGN KEY(book_id) REFERENCES books (id)
);
INSERT INTO "grabs" VALUES(1,1,'Test Book [EPUB]',NULL,'TestIndexer',NULL,'EBOOK','FAILED','x','2026-12-28 02:38:35',NULL,NULL,NULL,NULL,NULL);
CREATE TABLE import_list_items (
	id INTEGER NOT NULL, 
	list_id INTEGER NOT NULL, 
	item_key VARCHAR(256) NOT NULL, 
	title VARCHAR(512) NOT NULL, 
	author VARCHAR(256), 
	isbn13 VARCHAR(13), 
	status VARCHAR(16) NOT NULL, 
	book_id INTEGER, 
	note TEXT, 
	attempts INTEGER NOT NULL, 
	first_seen_at DATETIME DEFAULT CURRENT_TIMESTAMP NOT NULL, 
	updated_at DATETIME, 
	PRIMARY KEY (id), 
	CONSTRAINT uq_import_list_item UNIQUE (list_id, item_key), 
	FOREIGN KEY(list_id) REFERENCES import_lists (id), 
	FOREIGN KEY(book_id) REFERENCES books (id)
);
CREATE TABLE import_lists (
	id INTEGER NOT NULL, 
	name VARCHAR(128) NOT NULL, 
	kind VARCHAR(32) NOT NULL, 
	source VARCHAR(512) NOT NULL, 
	shelf VARCHAR(128), 
	want_ebook BOOLEAN NOT NULL, 
	want_audiobook BOOLEAN NOT NULL, 
	enabled BOOLEAN NOT NULL, 
	created_at DATETIME DEFAULT CURRENT_TIMESTAMP NOT NULL, 
	last_synced_at DATETIME, 
	last_error TEXT, 
	last_added INTEGER NOT NULL, 
	api_key VARCHAR(256), 
	PRIMARY KEY (id)
);
CREATE TABLE notification_log (
	id INTEGER NOT NULL, 
	event VARCHAR(64) NOT NULL, 
	channel VARCHAR(32) NOT NULL, 
	ok BOOLEAN NOT NULL, 
	error TEXT, 
	title VARCHAR(512), 
	summary TEXT, 
	sent_at DATETIME DEFAULT CURRENT_TIMESTAMP NOT NULL, 
	PRIMARY KEY (id)
);
CREATE TABLE search_states (
	id INTEGER NOT NULL, 
	book_id INTEGER NOT NULL, 
	format VARCHAR(9) NOT NULL, 
	last_searched_at DATETIME, 
	misses INTEGER NOT NULL, 
	PRIMARY KEY (id), 
	CONSTRAINT uq_search_state_book_format UNIQUE (book_id, format), 
	FOREIGN KEY(book_id) REFERENCES books (id)
);
CREATE TABLE series (
	id INTEGER NOT NULL, 
	name VARCHAR(255) NOT NULL, 
	author_id INTEGER NOT NULL, 
	foreign_id VARCHAR(128), 
	metadata_provider VARCHAR(64), 
	monitored BOOLEAN NOT NULL, 
	last_refreshed_at DATETIME, 
	last_refresh_added INTEGER, 
	last_refresh_linked INTEGER, 
	quality_overrides TEXT, 
	PRIMARY KEY (id), 
	FOREIGN KEY(author_id) REFERENCES authors (id)
);
CREATE TABLE settings (
	"key" VARCHAR(128) NOT NULL, 
	value TEXT, 
	updated_at DATETIME DEFAULT CURRENT_TIMESTAMP NOT NULL, 
	PRIMARY KEY ("key")
);
INSERT INTO "settings" VALUES('download_client','qbittorrent','2026-12-28 02:38:35');
CREATE INDEX ix_authors_name ON authors (name);
CREATE INDEX ix_authors_foreign_id ON authors (foreign_id);
CREATE INDEX ix_notification_log_event ON notification_log (event);
CREATE INDEX ix_notification_log_sent_at ON notification_log (sent_at);
CREATE INDEX ix_series_name ON series (name);
CREATE INDEX ix_series_foreign_id ON series (foreign_id);
CREATE INDEX ix_books_publisher ON books (publisher);
CREATE INDEX ix_books_language ON books (language);
CREATE INDEX ix_books_foreign_id ON books (foreign_id);
CREATE INDEX ix_books_isbn13 ON books (isbn13);
CREATE INDEX ix_books_published_date ON books (published_date);
CREATE INDEX ix_books_title ON books (title);
CREATE INDEX ix_editions_book_id ON editions (book_id);
CREATE INDEX ix_grabs_created_at ON grabs (created_at);
CREATE INDEX ix_grabs_book_id ON grabs (book_id);
CREATE INDEX ix_grabs_status ON grabs (status);
CREATE INDEX ix_grabs_info_hash ON grabs (info_hash);
CREATE INDEX ix_search_states_book_id ON search_states (book_id);
CREATE INDEX ix_blocklist_created_at ON blocklist (created_at);
CREATE INDEX ix_blocklist_book_id ON blocklist (book_id);
CREATE INDEX ix_import_list_items_status ON import_list_items (status);
CREATE INDEX ix_import_list_items_list_id ON import_list_items (list_id);
CREATE INDEX ix_import_list_items_book_id ON import_list_items (book_id);
COMMIT;
