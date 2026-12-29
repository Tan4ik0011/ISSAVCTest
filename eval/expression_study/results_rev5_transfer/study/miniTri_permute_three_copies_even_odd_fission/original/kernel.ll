; ModuleID = '/workspace/eval/expression_study/results_rev5_transfer/study/miniTri_permute_three_copies_even_odd_fission/original/kernel.cpp'
source_filename = "/workspace/eval/expression_study/results_rev5_transfer/study/miniTri_permute_three_copies_even_odd_fission/original/kernel.cpp"
target datalayout = "e-m:e-p270:32:32-p271:32:32-p272:64:64-i64:64-f80:128-n8:16:32:64-S128"
target triple = "x86_64-pc-linux-gnu"

; Function Attrs: mustprogress nofree norecurse nosync nounwind uwtable
define dso_local void @_Z6kerneliPiS_S_S_S_S_(i32 noundef %0, i32* nocapture noundef readonly %1, i32* nocapture noundef readonly %2, i32* nocapture noundef readonly %3, i32* nocapture noundef writeonly %4, i32* nocapture noundef writeonly %5, i32* nocapture noundef writeonly %6) local_unnamed_addr #0 !dbg !9 {
  %8 = icmp sgt i32 %0, 0, !dbg !13
  br i1 %8, label %9, label %28, !dbg !14

9:                                                ; preds = %7
  %10 = zext i32 %0 to i64, !dbg !13
  %11 = and i64 %10, 1, !dbg !14
  %12 = icmp eq i32 %0, 1, !dbg !14
  br i1 %12, label %15, label %13, !dbg !14

13:                                               ; preds = %9
  %14 = and i64 %10, 4294967294, !dbg !14
  br label %29, !dbg !14

15:                                               ; preds = %29, %9
  %16 = phi i64 [ 0, %9 ], [ %51, %29 ]
  %17 = icmp eq i64 %11, 0, !dbg !14
  br i1 %17, label %28, label %18, !dbg !14

18:                                               ; preds = %15
  %19 = getelementptr inbounds i32, i32* %1, i64 %16, !dbg !15
  %20 = load i32, i32* %19, align 4, !dbg !15, !tbaa !16
  %21 = getelementptr inbounds i32, i32* %4, i64 %16, !dbg !20
  store i32 %20, i32* %21, align 4, !dbg !21, !tbaa !16
  %22 = getelementptr inbounds i32, i32* %2, i64 %16, !dbg !22
  %23 = load i32, i32* %22, align 4, !dbg !22, !tbaa !16
  %24 = getelementptr inbounds i32, i32* %5, i64 %16, !dbg !23
  store i32 %23, i32* %24, align 4, !dbg !24, !tbaa !16
  %25 = getelementptr inbounds i32, i32* %3, i64 %16, !dbg !25
  %26 = load i32, i32* %25, align 4, !dbg !25, !tbaa !16
  %27 = getelementptr inbounds i32, i32* %6, i64 %16, !dbg !26
  store i32 %26, i32* %27, align 4, !dbg !27, !tbaa !16
  br label %28, !dbg !28

28:                                               ; preds = %18, %15, %7
  ret void, !dbg !28

29:                                               ; preds = %29, %13
  %30 = phi i64 [ 0, %13 ], [ %51, %29 ]
  %31 = phi i64 [ 0, %13 ], [ %52, %29 ]
  %32 = getelementptr inbounds i32, i32* %1, i64 %30, !dbg !15
  %33 = load i32, i32* %32, align 4, !dbg !15, !tbaa !16
  %34 = getelementptr inbounds i32, i32* %4, i64 %30, !dbg !20
  store i32 %33, i32* %34, align 4, !dbg !21, !tbaa !16
  %35 = getelementptr inbounds i32, i32* %2, i64 %30, !dbg !22
  %36 = load i32, i32* %35, align 4, !dbg !22, !tbaa !16
  %37 = getelementptr inbounds i32, i32* %5, i64 %30, !dbg !23
  store i32 %36, i32* %37, align 4, !dbg !24, !tbaa !16
  %38 = getelementptr inbounds i32, i32* %3, i64 %30, !dbg !25
  %39 = load i32, i32* %38, align 4, !dbg !25, !tbaa !16
  %40 = getelementptr inbounds i32, i32* %6, i64 %30, !dbg !26
  store i32 %39, i32* %40, align 4, !dbg !27, !tbaa !16
  %41 = or i64 %30, 1, !dbg !29
  %42 = getelementptr inbounds i32, i32* %1, i64 %41, !dbg !15
  %43 = load i32, i32* %42, align 4, !dbg !15, !tbaa !16
  %44 = getelementptr inbounds i32, i32* %4, i64 %41, !dbg !20
  store i32 %43, i32* %44, align 4, !dbg !21, !tbaa !16
  %45 = getelementptr inbounds i32, i32* %2, i64 %41, !dbg !22
  %46 = load i32, i32* %45, align 4, !dbg !22, !tbaa !16
  %47 = getelementptr inbounds i32, i32* %5, i64 %41, !dbg !23
  store i32 %46, i32* %47, align 4, !dbg !24, !tbaa !16
  %48 = getelementptr inbounds i32, i32* %3, i64 %41, !dbg !25
  %49 = load i32, i32* %48, align 4, !dbg !25, !tbaa !16
  %50 = getelementptr inbounds i32, i32* %6, i64 %41, !dbg !26
  store i32 %49, i32* %50, align 4, !dbg !27, !tbaa !16
  %51 = add nuw nsw i64 %30, 2, !dbg !29
  %52 = add i64 %31, 2, !dbg !14
  %53 = icmp eq i64 %52, %14, !dbg !14
  br i1 %53, label %15, label %29, !dbg !14, !llvm.loop !30
}

attributes #0 = { mustprogress nofree norecurse nosync nounwind uwtable "frame-pointer"="none" "min-legal-vector-width"="0" "no-trapping-math"="true" "stack-protector-buffer-size"="8" "target-cpu"="x86-64" "target-features"="+avx,+avx2,+crc32,+cx8,+fxsr,+mmx,+popcnt,+sse,+sse2,+sse3,+sse4.1,+sse4.2,+ssse3,+x87,+xsave" "tune-cpu"="generic" }

!llvm.dbg.cu = !{!0}
!llvm.module.flags = !{!2, !3, !4, !5, !6, !7}
!llvm.ident = !{!8}

!0 = distinct !DICompileUnit(language: DW_LANG_C_plus_plus_14, file: !1, producer: "Debian clang version 14.0.6", isOptimized: true, runtimeVersion: 0, emissionKind: LineTablesOnly, splitDebugInlining: false, nameTableKind: None)
!1 = !DIFile(filename: "/workspace/eval/expression_study/results_rev5_transfer/study/miniTri_permute_three_copies_even_odd_fission/original/kernel.cpp", directory: "/workspace/eval/expression_study/results_rev5_transfer/study/miniTri_permute_three_copies_even_odd_fission/original", checksumkind: CSK_MD5, checksum: "f2c80c900233b5c0c8ecb903a7b74596")
!2 = !{i32 7, !"Dwarf Version", i32 5}
!3 = !{i32 2, !"Debug Info Version", i32 3}
!4 = !{i32 1, !"wchar_size", i32 4}
!5 = !{i32 7, !"PIC Level", i32 2}
!6 = !{i32 7, !"PIE Level", i32 2}
!7 = !{i32 7, !"uwtable", i32 1}
!8 = !{!"Debian clang version 14.0.6"}
!9 = distinct !DISubprogram(name: "kernel", scope: !10, file: !10, line: 1, type: !11, scopeLine: 1, flags: DIFlagPrototyped | DIFlagAllCallsDescribed, spFlags: DISPFlagDefinition | DISPFlagOptimized, unit: !0, retainedNodes: !12)
!10 = !DIFile(filename: "kernel.cpp", directory: "/workspace/eval/expression_study/results_rev5_transfer/study/miniTri_permute_three_copies_even_odd_fission/original", checksumkind: CSK_MD5, checksum: "f2c80c900233b5c0c8ecb903a7b74596")
!11 = !DISubroutineType(types: !12)
!12 = !{}
!13 = !DILocation(line: 2, column: 25, scope: !9)
!14 = !DILocation(line: 2, column: 1, scope: !9)
!15 = !DILocation(line: 4, column: 22, scope: !9)
!16 = !{!17, !17, i64 0}
!17 = !{!"int", !18, i64 0}
!18 = !{!"omnipotent char", !19, i64 0}
!19 = !{!"Simple C++ TBAA"}
!20 = !DILocation(line: 4, column: 5, scope: !9)
!21 = !DILocation(line: 4, column: 20, scope: !9)
!22 = !DILocation(line: 5, column: 23, scope: !9)
!23 = !DILocation(line: 5, column: 5, scope: !9)
!24 = !DILocation(line: 5, column: 21, scope: !9)
!25 = !DILocation(line: 6, column: 23, scope: !9)
!26 = !DILocation(line: 6, column: 5, scope: !9)
!27 = !DILocation(line: 6, column: 21, scope: !9)
!28 = !DILocation(line: 8, column: 1, scope: !9)
!29 = !DILocation(line: 2, column: 35, scope: !9)
!30 = distinct !{!30, !14, !31, !32}
!31 = !DILocation(line: 7, column: 3, scope: !9)
!32 = !{!"llvm.loop.mustprogress"}
