"""分路由模块。

`server.app.create_app` 把每条路由直接挂在 app 上；本目录放**收口期**各包自己那条
`APIRouter`，由调度员最后统一 `app.include_router(...)` 接线。分出来的理由只有一个：
`src/server/app.py` 是八个包共用的接线文件，谁都不许改（收口规则第一条）。
"""
