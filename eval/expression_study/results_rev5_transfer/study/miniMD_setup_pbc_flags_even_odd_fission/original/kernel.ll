; ModuleID = '/workspace/eval/expression_study/results_rev5_transfer/study/miniMD_setup_pbc_flags_even_odd_fission/original/kernel.cpp'
source_filename = "/workspace/eval/expression_study/results_rev5_transfer/study/miniMD_setup_pbc_flags_even_odd_fission/original/kernel.cpp"
target datalayout = "e-m:e-p270:32:32-p271:32:32-p272:64:64-i64:64-f80:128-n8:16:32:64-S128"
target triple = "x86_64-pc-linux-gnu"

; Function Attrs: mustprogress nofree norecurse nosync nounwind uwtable
define dso_local void @_Z6kerneliPiS_S_S_S_(i32 noundef %0, i32* nocapture noundef readonly %1, i32* nocapture noundef readonly %2, i32* nocapture noundef readonly %3, i32* nocapture noundef readonly %4, i32* nocapture noundef writeonly %5) local_unnamed_addr #0 !dbg !9 {
  %7 = icmp sgt i32 %0, 0, !dbg !13
  br i1 %7, label %8, label %117, !dbg !14

8:                                                ; preds = %6
  %9 = zext i32 %0 to i64, !dbg !13
  %10 = icmp ult i32 %0, 8, !dbg !14
  br i1 %10, label %115, label %11, !dbg !14

11:                                               ; preds = %8
  %12 = shl nuw nsw i64 %9, 2, !dbg !14
  %13 = getelementptr i32, i32* %5, i64 %12, !dbg !14
  %14 = getelementptr i32, i32* %1, i64 %9, !dbg !14
  %15 = getelementptr i32, i32* %2, i64 %9, !dbg !14
  %16 = getelementptr i32, i32* %3, i64 %9, !dbg !14
  %17 = getelementptr i32, i32* %4, i64 %9, !dbg !14
  %18 = icmp ugt i32* %14, %5, !dbg !14
  %19 = icmp ugt i32* %13, %1, !dbg !14
  %20 = and i1 %18, %19, !dbg !14
  %21 = icmp ugt i32* %15, %5, !dbg !14
  %22 = icmp ugt i32* %13, %2, !dbg !14
  %23 = and i1 %21, %22, !dbg !14
  %24 = or i1 %20, %23, !dbg !14
  %25 = icmp ugt i32* %16, %5, !dbg !14
  %26 = icmp ugt i32* %13, %3, !dbg !14
  %27 = and i1 %25, %26, !dbg !14
  %28 = or i1 %24, %27, !dbg !14
  %29 = icmp ugt i32* %17, %5, !dbg !14
  %30 = icmp ugt i32* %13, %4, !dbg !14
  %31 = and i1 %29, %30, !dbg !14
  %32 = or i1 %28, %31, !dbg !14
  br i1 %32, label %115, label %33, !dbg !14

33:                                               ; preds = %11
  %34 = and i64 %9, 4294967288, !dbg !14
  %35 = add nsw i64 %34, -8, !dbg !14
  %36 = lshr exact i64 %35, 3, !dbg !14
  %37 = add nuw nsw i64 %36, 1, !dbg !14
  %38 = and i64 %37, 1, !dbg !14
  %39 = icmp eq i64 %35, 0, !dbg !14
  br i1 %39, label %89, label %40, !dbg !14

40:                                               ; preds = %33
  %41 = and i64 %37, 4611686018427387902, !dbg !14
  %42 = getelementptr inbounds i32, i32* %5, i64 -3
  %43 = getelementptr inbounds i32, i32* %5, i64 -3
  br label %44, !dbg !14

44:                                               ; preds = %44, %40
  %45 = phi i64 [ 0, %40 ], [ %86, %44 ], !dbg !15
  %46 = phi i64 [ 0, %40 ], [ %87, %44 ]
  %47 = getelementptr inbounds i32, i32* %1, i64 %45, !dbg !15
  %48 = bitcast i32* %47 to <8 x i32>*, !dbg !16
  %49 = load <8 x i32>, <8 x i32>* %48, align 4, !dbg !16, !tbaa !17, !alias.scope !21
  %50 = shl nsw i64 %45, 2, !dbg !15
  %51 = getelementptr inbounds i32, i32* %2, i64 %45, !dbg !15
  %52 = bitcast i32* %51 to <8 x i32>*, !dbg !24
  %53 = load <8 x i32>, <8 x i32>* %52, align 4, !dbg !24, !tbaa !17, !alias.scope !25
  %54 = getelementptr inbounds i32, i32* %3, i64 %45, !dbg !15
  %55 = bitcast i32* %54 to <8 x i32>*, !dbg !27
  %56 = load <8 x i32>, <8 x i32>* %55, align 4, !dbg !27, !tbaa !17, !alias.scope !28
  %57 = getelementptr inbounds i32, i32* %4, i64 %45, !dbg !15
  %58 = bitcast i32* %57 to <8 x i32>*, !dbg !30
  %59 = load <8 x i32>, <8 x i32>* %58, align 4, !dbg !30, !tbaa !17, !alias.scope !31
  %60 = or i64 %50, 3, !dbg !15
  %61 = getelementptr inbounds i32, i32* %42, i64 %60, !dbg !15
  %62 = bitcast i32* %61 to <32 x i32>*, !dbg !15
  %63 = shufflevector <8 x i32> %49, <8 x i32> %53, <16 x i32> <i32 0, i32 1, i32 2, i32 3, i32 4, i32 5, i32 6, i32 7, i32 8, i32 9, i32 10, i32 11, i32 12, i32 13, i32 14, i32 15>, !dbg !33
  %64 = shufflevector <8 x i32> %56, <8 x i32> %59, <16 x i32> <i32 0, i32 1, i32 2, i32 3, i32 4, i32 5, i32 6, i32 7, i32 8, i32 9, i32 10, i32 11, i32 12, i32 13, i32 14, i32 15>, !dbg !33
  %65 = shufflevector <16 x i32> %63, <16 x i32> %64, <32 x i32> <i32 0, i32 8, i32 16, i32 24, i32 1, i32 9, i32 17, i32 25, i32 2, i32 10, i32 18, i32 26, i32 3, i32 11, i32 19, i32 27, i32 4, i32 12, i32 20, i32 28, i32 5, i32 13, i32 21, i32 29, i32 6, i32 14, i32 22, i32 30, i32 7, i32 15, i32 23, i32 31>, !dbg !33
  store <32 x i32> %65, <32 x i32>* %62, align 4, !dbg !33, !tbaa !17
  %66 = or i64 %45, 8, !dbg !15
  %67 = getelementptr inbounds i32, i32* %1, i64 %66, !dbg !15
  %68 = bitcast i32* %67 to <8 x i32>*, !dbg !16
  %69 = load <8 x i32>, <8 x i32>* %68, align 4, !dbg !16, !tbaa !17, !alias.scope !21
  %70 = shl nsw i64 %66, 2, !dbg !15
  %71 = getelementptr inbounds i32, i32* %2, i64 %66, !dbg !15
  %72 = bitcast i32* %71 to <8 x i32>*, !dbg !24
  %73 = load <8 x i32>, <8 x i32>* %72, align 4, !dbg !24, !tbaa !17, !alias.scope !25
  %74 = getelementptr inbounds i32, i32* %3, i64 %66, !dbg !15
  %75 = bitcast i32* %74 to <8 x i32>*, !dbg !27
  %76 = load <8 x i32>, <8 x i32>* %75, align 4, !dbg !27, !tbaa !17, !alias.scope !28
  %77 = getelementptr inbounds i32, i32* %4, i64 %66, !dbg !15
  %78 = bitcast i32* %77 to <8 x i32>*, !dbg !30
  %79 = load <8 x i32>, <8 x i32>* %78, align 4, !dbg !30, !tbaa !17, !alias.scope !31
  %80 = or i64 %70, 3, !dbg !15
  %81 = getelementptr inbounds i32, i32* %43, i64 %80, !dbg !15
  %82 = bitcast i32* %81 to <32 x i32>*, !dbg !15
  %83 = shufflevector <8 x i32> %69, <8 x i32> %73, <16 x i32> <i32 0, i32 1, i32 2, i32 3, i32 4, i32 5, i32 6, i32 7, i32 8, i32 9, i32 10, i32 11, i32 12, i32 13, i32 14, i32 15>, !dbg !33
  %84 = shufflevector <8 x i32> %76, <8 x i32> %79, <16 x i32> <i32 0, i32 1, i32 2, i32 3, i32 4, i32 5, i32 6, i32 7, i32 8, i32 9, i32 10, i32 11, i32 12, i32 13, i32 14, i32 15>, !dbg !33
  %85 = shufflevector <16 x i32> %83, <16 x i32> %84, <32 x i32> <i32 0, i32 8, i32 16, i32 24, i32 1, i32 9, i32 17, i32 25, i32 2, i32 10, i32 18, i32 26, i32 3, i32 11, i32 19, i32 27, i32 4, i32 12, i32 20, i32 28, i32 5, i32 13, i32 21, i32 29, i32 6, i32 14, i32 22, i32 30, i32 7, i32 15, i32 23, i32 31>, !dbg !33
  store <32 x i32> %85, <32 x i32>* %82, align 4, !dbg !33, !tbaa !17
  %86 = add nuw i64 %45, 16, !dbg !15
  %87 = add i64 %46, 2, !dbg !15
  %88 = icmp eq i64 %87, %41, !dbg !15
  br i1 %88, label %89, label %44, !dbg !15, !llvm.loop !34

89:                                               ; preds = %44, %33
  %90 = phi i64 [ 0, %33 ], [ %86, %44 ]
  %91 = icmp eq i64 %38, 0, !dbg !15
  br i1 %91, label %113, label %92, !dbg !15

92:                                               ; preds = %89
  %93 = getelementptr inbounds i32, i32* %1, i64 %90, !dbg !15
  %94 = bitcast i32* %93 to <8 x i32>*, !dbg !16
  %95 = load <8 x i32>, <8 x i32>* %94, align 4, !dbg !16, !tbaa !17, !alias.scope !21
  %96 = shl nsw i64 %90, 2, !dbg !15
  %97 = getelementptr inbounds i32, i32* %2, i64 %90, !dbg !15
  %98 = bitcast i32* %97 to <8 x i32>*, !dbg !24
  %99 = load <8 x i32>, <8 x i32>* %98, align 4, !dbg !24, !tbaa !17, !alias.scope !25
  %100 = getelementptr inbounds i32, i32* %3, i64 %90, !dbg !15
  %101 = bitcast i32* %100 to <8 x i32>*, !dbg !27
  %102 = load <8 x i32>, <8 x i32>* %101, align 4, !dbg !27, !tbaa !17, !alias.scope !28
  %103 = getelementptr inbounds i32, i32* %4, i64 %90, !dbg !15
  %104 = bitcast i32* %103 to <8 x i32>*, !dbg !30
  %105 = load <8 x i32>, <8 x i32>* %104, align 4, !dbg !30, !tbaa !17, !alias.scope !31
  %106 = or i64 %96, 3, !dbg !15
  %107 = getelementptr inbounds i32, i32* %5, i64 -3, !dbg !15
  %108 = getelementptr inbounds i32, i32* %107, i64 %106, !dbg !15
  %109 = bitcast i32* %108 to <32 x i32>*, !dbg !15
  %110 = shufflevector <8 x i32> %95, <8 x i32> %99, <16 x i32> <i32 0, i32 1, i32 2, i32 3, i32 4, i32 5, i32 6, i32 7, i32 8, i32 9, i32 10, i32 11, i32 12, i32 13, i32 14, i32 15>, !dbg !33
  %111 = shufflevector <8 x i32> %102, <8 x i32> %105, <16 x i32> <i32 0, i32 1, i32 2, i32 3, i32 4, i32 5, i32 6, i32 7, i32 8, i32 9, i32 10, i32 11, i32 12, i32 13, i32 14, i32 15>, !dbg !33
  %112 = shufflevector <16 x i32> %110, <16 x i32> %111, <32 x i32> <i32 0, i32 8, i32 16, i32 24, i32 1, i32 9, i32 17, i32 25, i32 2, i32 10, i32 18, i32 26, i32 3, i32 11, i32 19, i32 27, i32 4, i32 12, i32 20, i32 28, i32 5, i32 13, i32 21, i32 29, i32 6, i32 14, i32 22, i32 30, i32 7, i32 15, i32 23, i32 31>, !dbg !33
  store <32 x i32> %112, <32 x i32>* %109, align 4, !dbg !33, !tbaa !17
  br label %113, !dbg !14

113:                                              ; preds = %89, %92
  %114 = icmp eq i64 %34, %9, !dbg !14
  br i1 %114, label %117, label %115, !dbg !14

115:                                              ; preds = %11, %8, %113
  %116 = phi i64 [ 0, %11 ], [ 0, %8 ], [ %34, %113 ]
  br label %118, !dbg !14

117:                                              ; preds = %118, %113, %6
  ret void, !dbg !38

118:                                              ; preds = %115, %118
  %119 = phi i64 [ %136, %118 ], [ %116, %115 ]
  %120 = getelementptr inbounds i32, i32* %1, i64 %119, !dbg !16
  %121 = load i32, i32* %120, align 4, !dbg !16, !tbaa !17
  %122 = shl nsw i64 %119, 2, !dbg !39
  %123 = getelementptr inbounds i32, i32* %5, i64 %122, !dbg !40
  store i32 %121, i32* %123, align 4, !dbg !41, !tbaa !17
  %124 = getelementptr inbounds i32, i32* %2, i64 %119, !dbg !24
  %125 = load i32, i32* %124, align 4, !dbg !24, !tbaa !17
  %126 = or i64 %122, 1, !dbg !42
  %127 = getelementptr inbounds i32, i32* %5, i64 %126, !dbg !43
  store i32 %125, i32* %127, align 4, !dbg !44, !tbaa !17
  %128 = getelementptr inbounds i32, i32* %3, i64 %119, !dbg !27
  %129 = load i32, i32* %128, align 4, !dbg !27, !tbaa !17
  %130 = or i64 %122, 2, !dbg !45
  %131 = getelementptr inbounds i32, i32* %5, i64 %130, !dbg !46
  store i32 %129, i32* %131, align 4, !dbg !47, !tbaa !17
  %132 = getelementptr inbounds i32, i32* %4, i64 %119, !dbg !30
  %133 = load i32, i32* %132, align 4, !dbg !30, !tbaa !17
  %134 = or i64 %122, 3, !dbg !48
  %135 = getelementptr inbounds i32, i32* %5, i64 %134, !dbg !49
  store i32 %133, i32* %135, align 4, !dbg !33, !tbaa !17
  %136 = add nuw nsw i64 %119, 1, !dbg !15
  %137 = icmp eq i64 %136, %9, !dbg !13
  br i1 %137, label %117, label %118, !dbg !14, !llvm.loop !50
}

attributes #0 = { mustprogress nofree norecurse nosync nounwind uwtable "frame-pointer"="none" "min-legal-vector-width"="0" "no-trapping-math"="true" "stack-protector-buffer-size"="8" "target-cpu"="x86-64" "target-features"="+avx,+avx2,+crc32,+cx8,+fxsr,+mmx,+popcnt,+sse,+sse2,+sse3,+sse4.1,+sse4.2,+ssse3,+x87,+xsave" "tune-cpu"="generic" }

!llvm.dbg.cu = !{!0}
!llvm.module.flags = !{!2, !3, !4, !5, !6, !7}
!llvm.ident = !{!8}

!0 = distinct !DICompileUnit(language: DW_LANG_C_plus_plus_14, file: !1, producer: "Debian clang version 14.0.6", isOptimized: true, runtimeVersion: 0, emissionKind: LineTablesOnly, splitDebugInlining: false, nameTableKind: None)
!1 = !DIFile(filename: "/workspace/eval/expression_study/results_rev5_transfer/study/miniMD_setup_pbc_flags_even_odd_fission/original/kernel.cpp", directory: "/workspace/eval/expression_study/results_rev5_transfer/study/miniMD_setup_pbc_flags_even_odd_fission/original", checksumkind: CSK_MD5, checksum: "41612ac0a5960ddc958eb98131ebb39d")
!2 = !{i32 7, !"Dwarf Version", i32 5}
!3 = !{i32 2, !"Debug Info Version", i32 3}
!4 = !{i32 1, !"wchar_size", i32 4}
!5 = !{i32 7, !"PIC Level", i32 2}
!6 = !{i32 7, !"PIE Level", i32 2}
!7 = !{i32 7, !"uwtable", i32 1}
!8 = !{!"Debian clang version 14.0.6"}
!9 = distinct !DISubprogram(name: "kernel", scope: !10, file: !10, line: 1, type: !11, scopeLine: 1, flags: DIFlagPrototyped | DIFlagAllCallsDescribed, spFlags: DISPFlagDefinition | DISPFlagOptimized, unit: !0, retainedNodes: !12)
!10 = !DIFile(filename: "kernel.cpp", directory: "/workspace/eval/expression_study/results_rev5_transfer/study/miniMD_setup_pbc_flags_even_odd_fission/original", checksumkind: CSK_MD5, checksum: "41612ac0a5960ddc958eb98131ebb39d")
!11 = !DISubroutineType(types: !12)
!12 = !{}
!13 = !DILocation(line: 2, column: 26, scope: !9)
!14 = !DILocation(line: 2, column: 1, scope: !9)
!15 = !DILocation(line: 2, column: 40, scope: !9)
!16 = !DILocation(line: 4, column: 32, scope: !9)
!17 = !{!18, !18, i64 0}
!18 = !{!"int", !19, i64 0}
!19 = !{!"omnipotent char", !20, i64 0}
!20 = !{!"Simple C++ TBAA"}
!21 = !{!22}
!22 = distinct !{!22, !23}
!23 = distinct !{!23, !"LVerDomain"}
!24 = !DILocation(line: 5, column: 32, scope: !9)
!25 = !{!26}
!26 = distinct !{!26, !23}
!27 = !DILocation(line: 6, column: 32, scope: !9)
!28 = !{!29}
!29 = distinct !{!29, !23}
!30 = !DILocation(line: 7, column: 32, scope: !9)
!31 = !{!32}
!32 = distinct !{!32, !23}
!33 = !DILocation(line: 7, column: 30, scope: !9)
!34 = distinct !{!34, !14, !35, !36, !37}
!35 = !DILocation(line: 8, column: 3, scope: !9)
!36 = !{!"llvm.loop.mustprogress"}
!37 = !{!"llvm.loop.isvectorized", i32 1}
!38 = !DILocation(line: 9, column: 1, scope: !9)
!39 = !DILocation(line: 4, column: 21, scope: !9)
!40 = !DILocation(line: 4, column: 5, scope: !9)
!41 = !DILocation(line: 4, column: 30, scope: !9)
!42 = !DILocation(line: 5, column: 25, scope: !9)
!43 = !DILocation(line: 5, column: 5, scope: !9)
!44 = !DILocation(line: 5, column: 30, scope: !9)
!45 = !DILocation(line: 6, column: 25, scope: !9)
!46 = !DILocation(line: 6, column: 5, scope: !9)
!47 = !DILocation(line: 6, column: 30, scope: !9)
!48 = !DILocation(line: 7, column: 25, scope: !9)
!49 = !DILocation(line: 7, column: 5, scope: !9)
!50 = distinct !{!50, !14, !35, !36, !37}
