# 说话人标签漂移修复与验收

## 行为

文字识别继续使用原转录服务。macOS 新增本机说话人分离：对整段原始音频运行分段模型、声纹模型与全局聚类，再用原始时间轴给转录片段分配匿名标签。文字和时间戳不改写。

- 跨块标签仅凭重复语音对齐；不再把静音前后的发言、同名局部标签或短插话当作同一人。
- 无对齐证据、冲突映射、短于一秒的发言、明显混合说话人的句子保留待确认。
- `provider_speaker` 和 `speaker_chunk` 保留服务返回的局部标签与分块来源；`speaker_turns` 保留独立音频分离时间线。
- `processing.n_speakers` 原本是合并后的标签计数，未作为人数参数传给 MiniMax。新结果另记 `speaker_count_source`、`n_speaker_labels`、`requested_n_speakers`，区分估计值与用户指定值。
- 匿名标签不等于真实姓名。`speaker_identity_verified=false`；声纹分离不能证明某个标签对应某个人名。
- 分离时间线的 `confidence` 是聚类轮廓系数，可能为负；`speaker_score_type=silhouette_coefficient`。它不是校准后的正确率。转录片段的 `speaker_overlap_ratio` 是时间覆盖比例。

## 模型准备

在 macOS 设置 → 转录 → 本机说话人分离中安装模型。首次下载约 32 MiB，预留约 96 MiB 空间；安装校验失败不会发布半下载模型。音频在本机处理。模型来源、固定 SHA256 见 `plugscribe/diarization.py`。

运行时：sherpa-onnx 1.13.8 CPU universal2；模型：pyannote segmentation 3.0 INT8 和 WeSpeaker 中文 CN-Celeb ResNet34 LM。许可随运行时放在 `diarization/LICENSES.txt`。

说话人数默认自动估计；确定实际人数时可填写。人数是约束，不是身份验证。未安装模型时沿用服务的未验证标签并写出警告；已安装的本机分离运行失败时任务失败，可重试，不静默退回局部标签。

现有转录不会自动改写。重新转录后应用新处理；重新转录可能产生远程识别用量。

## 整份稿件编辑说话人

录音详情中点击说话人名字，可填写新名字，或选择当前录音中的已有说话人。选择已有说话人会将该标签的全部发言统一归到目标说话人；填写与已有自定义名字相同的名字也会合并。操作作用于整份转录，不暴露识别切片，也不提供单句归属编辑。

名字保存在当前录音 JSON 的 `speaker_names` 中，合并保留 `original_speaker`；服务原标签仍保留。界面、复制内容与现有 Markdown/TXT/SRT 同步更新，不改文字、时间戳和录音。手工改过的 Markdown 保留，并生成新的稿件文件。修改不调用转录 API，也不重新读取或复制音频；导出失败时修改保留，可用重试完成导出。

单纯重命名不会建立声纹档案。`processing.n_speakers` 保留模型估计值，`n_speaker_labels` 记录合并后的标签数；重命名不能证明每句话的身份归属正确。

## 跨录音认人

macOS 的录音完成本机说话人分离后，详情页编辑名字时可勾选“记住这个人的声音”。从无重叠、至少六秒且彼此间隔十五秒以上的发言中选三段，每段最多十二秒；三段声纹需彼此一致，声音混合或发言不足时不建档。自动匹配结果不会自动建档或学习。

后续录音继续整段分离，清晰发言提取的三份特征需全部匹配同一档案。最低余弦相似度为 0.75，与第二候选的差距至少 0.10；这些是保守筛选阈值，不是正确率或身份保证。匹配同一档案的标签可合并，未匹配的保留匿名标签。模型估计人数仍单独保留。

特征存放在应用数据目录的 `voiceprints/`（默认 `~/Library/Application Support/PlugScribe/voiceprints/`），目录仅当前用户可访问。`profiles.json` 保存用户确认的名字与声纹；`recordings/` 保存匿名特征供本条录音后续建档，原录音不会另存副本。特征不进入稿件 JSON、导出文件、网络请求或安装包。模型标识固定为 embedding 文件的 SHA256，模型不同的档案不混用。设置 → 转录 → 已记住的说话人可删除具名档案，删除后不再参与自动匹配，已有稿件名字不变。

首次在新版本处理录音后才会生成可建档特征；旧结果只重命名不产生声纹。未安装模型或关闭本机说话人分离时，不执行自动认人。匹配或特征提取失败保留匿名标签并写出警告；处理成功不代表每个声音都能认出。

2026-10-13 验证：从 `260916_1059` 建立两个声音的测试档案，在独立的 `261008_2200` 中，宝爷三段的最低匹配相似度 0.7682，成功填名；黄河最低 0.6528，按阈值保留匿名。Intel x86_64 运行时完成三段、每段 256 维的特征提取。以上为两条录音的样本验证，不代表全面识别率。

## 2026-10-13 真实样本结果

- 29 分钟双人录音，指定人数 2：原问题 21–23 分钟的五个长发言锚点保持一致；两个短插话不强行归属。文字和时间戳保持原值。耗时约 80 秒（Apple Silicon CPU）。
- 40 分钟具名参考字幕样本，自动人数：输出 2 个全局标签，耗时约 138 秒（同时执行其他验证）。
- **未通过项**：自动人数在另一段双人录音仍估计为 4。
- **回听确认通过**：40 分钟样本 `260916_1059` 开头约 11 秒「我真的忍不住想骂他几天」，用户于 2026-10-13 回听确认实际说话人为宝爷。三种独立声纹模型将其与约 17 秒的宝爷发言归为同一声音，与确认一致；参考字幕的黄河标签为误标。原参考字幕保留不改，该句验收使用回听确认的宝爷归属。回听片段位于 `build/diarization/260916_1059-speaker-review-00m08s-00m30s.wav`（原录音 00:08–00:30，播放器约第 3 秒）。这项确认不代表所有句子归属正确。
- 本机小模型方案已实现，跨块错误拼接回归通过；全面质量验收尚未通过，不发布公开版本。

## Intel Mac 构建

Apple Silicon 主机使用 universal2 CPython 3.12、目标为 x86_64 的 FFmpeg/whisper-cli 和 universal2 sherpa-onnx 运行时交叉构建。构建工具自身原生运行；不要求 Intel 构建硬件。

```sh
/Library/Frameworks/Python.framework/Versions/3.12/bin/python3.12 packaging/macos/release_self_use.py --force --architecture x86_64 --python-framework /Library/Frameworks/Python.framework --version 0.1.0-beta.6 --local-runtime build/macos/local-runtime-x86_64
```

目标架构检查覆盖包内所有 Mach-O；隔离的内置 Python、FFmpeg、whisper-cli 与说话人分离运行时通过 Rosetta x86_64 执行。Whisper 完成真实中文片段识别，说话人分离完成三分钟音频推理。没有 Intel 真机，不能将 Rosetta 检查表述为 Intel 真机验收。

## 依据

- [pyannote 全局分离实现](https://github.com/pyannote/pyannote-audio/blob/main/src/pyannote/audio/pipelines/speaker_diarization.py)
- [NeMo 模块化说话人分离](https://docs.nvidia.com/nemo-framework/user-guide/latest/nemotoolkit/asr/speaker_diarization/intro.html)
- [独立分离结果与已有 STT 合并](https://docs.pyannote.ai/tutorials/diarization-asr-merge)
- [sherpa-onnx 说话人分离](https://k2-fsa.github.io/sherpa/onnx/speaker-diarization/index.html)

## 2026-10-13 新录音归属修复

49 分钟真实录音的 446 段使用整段双人声音时间轴校准；两个独立声纹模型分别分离后，以各块内至少三段清晰发言建立 API 标签到全局声音的对应，最终 446 段归属一致，无缺失标签。短回应按已验证的块内声音对应归属，避免被同时发生的较长发言吞并。保留黄河、丹妮两个名字及全部文字、起止时间；Markdown、TXT、SRT 已同步重写。原始音频只读，不重新调用转录 API。
