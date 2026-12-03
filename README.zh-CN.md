# Autodesk MAX 导入器（Blender）

[English](README.md) · 简体中文

在 Blender 中直接打开 Autodesk 3ds Max 的 `.max` 文件，恢复其中保存的网格、材质、相机、灯光和动画。导入只需要 Blender，外部贴图从磁盘读取。

本分支版本为 **1.9.5**，基于上游 **1.9.4**。扩展清单声明最低支持 Blender **4.2.0**，本分支已在 Blender **5.2 LTS** 和 **5.3** 中完成安装及导入验证。[扩展清单](source/blender_manifest.toml) · [上游仓库](https://github.com/nrgsille76/io_scene_max)

## 安装与使用

1. 在本仓库根目录运行以下命令，构建扩展并校验生成的 ZIP。命令中的 `blender` 也可以替换为本机 Blender 可执行文件的路径。

   ```sh
   blender --background --factory-startup -c extension build --source-dir=./source
   blender --background --factory-startup -c extension validate ./io_scene_max-1.9.5.zip
   ```

2. 在 Blender 中打开 **编辑 → 首选项 → 获取扩展**，从右上角菜单选择 **从磁盘安装（Install from Disk）**，选取 `io_scene_max-1.9.5.zip` 并启用扩展。
3. 选择 **文件 → 导入 → Autodesk MAX (.max)**，打开场景文件。如果导入时出现警告，在 Blender **文本编辑器**的文本列表中选择本次生成的 `MAX Import Report`，即可按对象查看跳过原因、缺失贴图和近似处理方式。

## 可以导入哪些资产

| 资产 | 可以恢复的数据 |
| --- | --- |
| 网格 | Editable Mesh、Editable Poly 的拓扑和已保存的边，以及 UVW、顶点色、透明度、顶点照明、平滑组、逐面材质 ID 和显式面角法线。其他几何类型如果直接保存了相同的完整网格结构，也可以恢复。 |
| 基础几何体 | 根据已识别的参数重建长方体、平面、球体、圆锥、圆柱、圆环、胶囊体、管状体和几何球体（GeoSphere）。重建后的拓扑和 UV 可能与原始几何体有差异。 |
| 场景组织 | 节点父子关系、对象偏移、组头和静态仿射变换。兼容的几何实例共享同一份网格数据；源场景中的图层会导入为 Blender 集合。 |
| 曲线、文本、相机与灯光 | 已保存的贝塞尔样条、基本形状参数、文本轮廓和 TextPlus 可编辑文本；透视及正交相机、物理相机的镜头参数、标准灯、已识别的测光灯，以及相机和灯光的朝向目标。 |
| 材质与贴图 | 将已识别的材质参数与贴图映射到 Principled BSDF，包括标准 Bitmap 的平铺、指定 UV 通道、UDIM 和包含中文等 Unicode 字符的资产路径。找不到贴图、匹配到多个候选文件或遇到不支持的材质槽时，导入器会记录原因。 |
| 骨架与动画 | 通用骨骼对象、已识别的 Skin 蒙皮权重、位置／旋转／缩放（PRS）轨道，以及可转换成 Blender 形态键的普通 Morpher 通道。Bezier 和 TCB 的位置、旋转和缩放关键帧按保存的切线和 TCB 参数求值，包括 3ds Max 3 的 Bezier 布局。Euler XYZ、Position XYZ 和 Morpher 权重轨道在保存的值之间采用线性插值。 |

**在 Blender 中查找网格属性。** 顶点透明度保存在面角浮点属性 `max_vertex_alpha` 中；源文件同时含顶点色时，透明度也会写入 `Color` 的 A 分量。顶点照明保存在 `Illumination` 中。UVW 中的非零 W 分量保存在 `UVMap_W` 等配套属性中。超出 Blender 原生 UV 层数量上限的通道，会以同名的三分量面角向量属性保留。

### 已知限制

对于已识别的修改器堆栈，导入器可以读取文件中保存的基础网格。Max 视口中经过修改器计算的最终外形可能与之不同。Particle Flow、Biped 求解器、Loft 和 Teapot 等对象有时只保存了生成参数，缺少可直接读取的最终网格。

动态剪切、渐进式变形目标、原文字体与排版、高级相机光学效果、渲染器专有着色和未知的二进制编码仍有限制。测光灯会保留源文件中的光度值和单位，Blender 渲染时的功率采用近似值。

## 1.9.5 的验证结果

Blender 5.2 LTS 和 5.3 分别对同一批 **119 份真实 MAX 文件**进行了导入测试。每版都有 **117 份**生成了场景对象，文件级与对象级导入异常均为 **0**。其余两份是 Particle Flow 预设 `air_Fire Flies.max` 和 `air_Magic Dust.max`，其中没有可恢复的通用对象。已生成对象的场景中也可能有部分对象被跳过。两版 Blender 还分别在临时用户配置中安装了打包后的扩展，从 Studio 模板导入了 **87 个对象**。

| 样例 | 在 Blender 中核对的结果 |
| --- | --- |
| `Arm-skinned.max` | 恢复了 4 根首尾相连的骨骼、3 个顶点组；全部 154 个网格顶点都有蒙皮权重。 |
| `morph-completed.max` | 在 6,292 个顶点上恢复了 9 个形态键，并在选定的动画时刻核对了表情权重。 |
| `earth_Man Turn To Sand.max` | 全部 14,428 个面角的透明度与源文件逐值一致，包括大于 1 的值。 |
| Studio 模板 | 车轮实例共享网格；相机焦距为 40 mm、传感器宽度为 36 mm；3 盏矩形测光灯的尺寸与原始记录一致。另核对了玻璃材质的透射和折射率。 |
| `air_Bubble Pin Burst.max` | 按保存半径恢复了 GeoSphere，包含 162 个顶点、320 个三角面，保留了平滑着色并生成了 UV。 |

样本集中未出现的部分情况另用合成数据验证，包括几何类型未知但带有标准网格的对象，以及高度为零的管状体。上述检查覆盖对象结构和抽查的参数值，最终渲染外观还取决于 Blender 中的材质和灯光。

### 复现检查

在仓库根目录运行基础检查，无需样例文件。

```sh
blender --background --factory-startup --python-exit-code 1 --python tests/smoke_import.py
blender --background --factory-startup --python-exit-code 1 --python tests/check_key_curves.py
```

如有本地 Studio 模板和预设目录，可运行第一条命令检查真实场景。第二条命令可批量检查一个或多个 MAX 文件或目录，并列出被跳过的对象类型。外部样例需要单独准备，请将命令中的路径替换为实际路径。

```sh
blender --background --factory-startup --python-exit-code 1 --python tests/smoke_import.py -- --studio "/path/to/Studio.template/scene.max" --presets "/path/to/presets"
blender --background --factory-startup --python-exit-code 1 --python tests/audit_corpus.py -- --all-skipped "/path/to/fixtures"
```

## 上游、致谢与许可

原作者为 Sebastian Schrand、Jens M. Plonka 和 Philippe Lagadec，上游维护者为 Sebastian Sille（NRGSille）。项目使用了 FreeCAD Importer3D 和 olefile 解析器的代码。[Importer3D](https://github.com/jmplonka/Importer3D) · [olefile](https://github.com/decalage2/olefile)

上游版本也发布在 Blender 扩展平台。[上游扩展页面](https://extensions.blender.org/add-ons/io-scene-max) · [上游问题跟踪](https://github.com/nrgsille76/io_scene_max/issues) · [Blender 扩展说明](https://extensions.blender.org/about) · [仓库许可证文本](LICENSE)
