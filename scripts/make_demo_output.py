"""Build a demo project with hand-written Traditional Chinese translations (for README screenshots).

Usage: make_demo_output.py <output_root>
"""
import sys
from pathlib import Path

from pdftran.pipeline import Project
from pdftran.translate import TranslationResult

SCHED = ("排程器會監看尚未指派節點的新建 Pod。對於找到的每個 Pod，排程器負責為它找出最適合執行的節點，"
         "並考量資源需求、親和性規則，以及限制工作負載可放置位置的污點（taint）與容忍度（toleration）。")
VERT = ("垂直擴展則是改變既有 Pod 的資源。由於這通常需要重新啟動 Pod，因此主要用於難以複製的工作負載，"
        "例如把所有狀態都放在記憶體中的單一執行個體資料庫。")

PAGES = {
    1: TranslationResult(
        page_translation=(
            "== 容器編排簡介\n\n"
            "容器編排可自動化容器化應用程式的部署、擴展與管理。叢集由多個節點組成，每個節點都執行容器執行環境，"
            "負責執行由控制平面所排程的工作負載。\n\n"
            "Kubernetes 是目前最廣泛使用的編排器。它將容器分組為 Pod（最小的可部署單位），並透過 Service "
            "對外公開，讓其他元件不必知道 Pod 目前執行在何處，也能找到它。\n\n"
            "== 排程"
        ),
        new_terms=[
            {"source": "Pod", "target": "Pod", "note": "保留原文"},
            {"source": "Service", "target": "服務（Service）", "note": "Kubernetes 物件"},
        ],
    ),
    2: TranslationResult(
        carry_translation=SCHED,
        page_translation=(
            "操作人員可以透過節點選擇器影響放置位置。節點選擇器是最簡單、也最建議使用的限制形式："
            "它會比對節點上的標籤與 Pod 所要求的標籤。\n\n"
            "== 擴展\n\n"
            "水平擴展會在負載增加時新增 Pod 的副本。Horizontal Pod Autoscaler 會觀察 CPU 使用率等指標，"
            "並據此調整 Deployment 的副本數，且永遠維持在設定的最小值與最大值之間。"
        ),
        new_terms=[{"source": "taint", "target": "污點", "note": "節點排斥屬性"}],
    ),
    3: TranslationResult(
        carry_translation=VERT,
        page_translation=(
            "== 網路\n\n"
            "每個 Pod 都有自己的 IP 位址，因此 Pod 之間不需要網路位址轉譯即可通訊。服務會提供穩定的虛擬 IP，"
            "並將流量負載平衡到符合其選擇器的健康 Pod，讓用戶端不受個別 Pod 不斷建立與銷毀的影響。\n\n"
            "Ingress 資源在服務之上加入 HTTP 路由。Ingress 控制器會讀取這些規則並設定反向代理，"
            "讓許多應用程式共用同一個對外位址，同時仍能以不同的主機名稱與路徑存取。"
        ),
        new_terms=[],
    ),
}


def main(root: Path, pdf: Path):
    proj = Project.create(root, "demo", pdf.read_bytes(), "demo")
    proj.run(lambda req: PAGES[req.page])


if __name__ == "__main__":
    main(Path(sys.argv[1]), Path("samples/demo.pdf"))
