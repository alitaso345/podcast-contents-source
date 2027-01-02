# AIと組む

AIを使ったエンジニアリングを、仕組みから学ぶポッドキャストです。
AIエージェントを使って開発している人に向けて、操作の手順ではなく「なぜそうなるのか」を、解説役と聞き役の対話で話します。

**RSS**: `https://alitaso345.github.io/podcast-contents-source/feed.xml`

このURLを、お使いのポッドキャストアプリに貼ると聴けます。番組の画面で古い順に並べると、第1回から順に聴けます。
原稿は [`episodes`](episodes) にあり、どの回も最後に出典へのリンクがあります。

Anthropicとは関係のない、非公式の学習番組です。Anthropicが公開している講座、説明書、技術ブログをもとに、原稿はAIが書き、合成音声が読み上げています。
内容は、各回の概要に書いた日に、出典で確かめたものです。公開日は、アプリで続けて流れないように、1週間おきに割り当てています。

## 回を足す

1. `git pull`で、いちばん新しい状態にします。前の回の音声は、配信のときに自動で足されています。
2. `episodes`に、`30-tools.md`のような名前で原稿を足します。書き方は、ほかの回と同じです。
3. `main`に入れます。音声とRSSが自動で作られ、アプリに新着として届きます。

話す内容を直した回は、音声も作り直されます。題名、概要、出典だけを直したときは、音声はそのままです。

配信には、このリポジトリの Settings → Pages で、「Source」を「GitHub Actions」にしておく必要があります。

## 手元で動かす

Python 3.12以上とffmpegが要ります。音声を作るときは、[AivisSpeech Engine](https://github.com/Aivis-Project/AivisSpeech-Engine)も動かしておきます。

```sh
python3 -m unittest              # 仕組みを確かめる
python3 -m podcast check         # 原稿の書き方を調べる
# 配信のときと同じ版の音声エンジンを動かす
docker run -d -p 127.0.0.1:10101:10101 "$(sed -n 's/^  ENGINE: //p' .github/workflows/publish.yml)"
python3 -m podcast read 3        # 第3回を、1文ずつどう読むか
python3 -m podcast audio 3       # 第3回の音声を作る
pip install faster-whisper
python3 -m podcast hear 3        # 音声を文字に起こし、原稿と違って聞こえる所を出す
```

手元で作った音声も一緒に入れると、配信のときに作り直しません。

読み間違いは、[`words.tsv`](words.tsv)に読みを書いて直します。足した言葉が前の回にも出てくると、その回の音声も作り直しになります。
どの回が作り直しになるかは、`python3 -m podcast pending`で分かります。言葉を消したときは、音声エンジンも動かし直してください。前の読みを覚えたままになるためです。

声と番組の説明は、[`show.toml`](show.toml)にあります。

表紙のもとの絵は、[`cover.svg`](cover.svg)です。

## 声

[AivisSpeech](https://aivis-project.com)で作っています。声のモデルは[AivisHub](https://hub.aivis-project.com)で公開されているもので、[ACML 1.0](https://github.com/Aivis-Project/ACML)の条件に従って使っています。

- 解説: AivisSpeech:阿井田 茂
- 聞き手: AivisSpeech:まお
