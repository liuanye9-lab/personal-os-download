CREATE TABLE capsule_links (
    id TEXT PRIMARY KEY,
    kind TEXT NOT NULL CHECK(kind IN ('web','feishu','workspace')),
    title TEXT NOT NULL,
    url TEXT NOT NULL,
    icon TEXT NOT NULL DEFAULT 'link',
    sort_order INTEGER NOT NULL DEFAULT 0,
    enabled INTEGER NOT NULL DEFAULT 1 CHECK(enabled IN (0,1)),
    created_at DATETIME DEFAULT CURRENT_TIMESTAMP
);
CREATE INDEX idx_capsule_links_order ON capsule_links(enabled,kind,sort_order,created_at);

INSERT INTO capsule_links(id,kind,title,url,icon,sort_order,enabled) VALUES
('00000000-0000-4000-8000-000000000001','workspace','DSH 桌面端','lay-island://workbench','desktopcomputer',10,1),
('00000000-0000-4000-8000-000000000002','workspace','Personal OS 主页','http://127.0.0.1:8765/?tab=home','house',20,1),
('00000000-0000-4000-8000-000000000003','workspace','素材库','http://127.0.0.1:8765/?tab=sources','tray.full',30,1),
('00000000-0000-4000-8000-000000000004','workspace','工坊','http://127.0.0.1:8765/?tab=workshop','hammer',40,1),
('00000000-0000-4000-8000-000000000005','workspace','认知图谱','http://127.0.0.1:8765/?tab=graph','point.3.connected.trianglepath.dotted',50,1),
('00000000-0000-4000-8000-000000000006','workspace','决策','http://127.0.0.1:8765/?tab=decisions','checkmark.seal',60,1),
('00000000-0000-4000-8000-000000000011','feishu','飞书多维表格','','tablecells',10,0),
('00000000-0000-4000-8000-000000000012','feishu','飞书 Wiki','','book.closed',20,0);
