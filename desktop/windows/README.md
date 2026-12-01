# LiNEA40 Layer Monitor for Windows

LiNEA40の現在のレイヤー、コンボ、ロータリーの割り当て、押したキーを最前面のウィンドウに表示します。

## 別のWindows PCで起動する

1. Python 3.11（64ビット）をインストールします。Windows用の `py` ランチャーとTcl/Tkを含めてください。`py -3.11 --version` で確認できます。
2. [リポジトリのZIP](https://github.com/kuroame3131/zmk-config-LiNEA40/archive/refs/heads/main.zip) をダウンロードし、フォルダに展開します。Gitでクローンしても使えます。
3. 展開先の `desktop/windows/Start.cmd` をダブルクリックします。初回はインターネット経由でBluetooth用の依存パッケージをインストールします。設定先はユーザーごとの `%LOCALAPPDATA%\LiNEA40-Overlay\venv311` です。
4. LiNEA40で新しいPC用のBluetoothプロファイルを選び、WindowsのBluetooth設定でペアリングします。以後はそのPCのプロファイルを選んでアプリを起動します。
5. 「自動追従」で「実機 / Base」が出たら、Space長押しでNumberに切り替わることを確認します（同梱配列の場合）。

## 表示とファームウェア

- レイヤーを選ぶと手動でプレビューできます。Bluetoothで使うときは「自動追従」に戻します。
- 「コンボ」で盤面上の金色の表示、「押下表示」で押したキーの点灯を個別に切り替えます。
- 接続時に表示用配列を右手から読み込みます。未接続時は同梱のプレビュー配列を表示します。
- レイヤー追従は通知対応の右手ファーム（#57以降の対応ビルド）、押下表示は[ビルド #63](https://github.com/kuroame3131/zmk-config-LiNEA40/actions/runs/46612961325) の実装が必要です。すでに対応版を書き込んだキーボードは別のPCでもそのまま使えます。ファームのソースと変更履歴は[PR #1](https://github.com/kuroame3131/zmk-config-LiNEA40/pull/1)にあります。
- 「押下表示（右手FW更新）」は、接続したファームが物理キーの通知に対応していないことを示します。接続に失敗した場合は、Windowsのペアリング、選択中のプロファイル、アプリの状態欄を確認してください。

## スリープ・再接続

復帰後はキーボードを一度起こし、PCのBluetoothプロファイルを選択します。アプリは応答が途絶えた場合に通信プロセスを作り直します。すぐにやり直すには「再接続」を押します。アプリはフォルダごと移動でき、Python環境はユーザーの `%LOCALAPPDATA%\LiNEA40-Overlay\venv311` を使います。
