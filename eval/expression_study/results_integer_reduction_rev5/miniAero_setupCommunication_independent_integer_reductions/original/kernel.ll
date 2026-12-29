; ModuleID = '/workspace/eval/expression_study/results_integer_reduction_rev5/miniAero_setupCommunication_independent_integer_reductions/original/kernel.cpp'
source_filename = "/workspace/eval/expression_study/results_integer_reduction_rev5/miniAero_setupCommunication_independent_integer_reductions/original/kernel.cpp"
target datalayout = "e-m:e-p270:32:32-p271:32:32-p272:64:64-i64:64-f80:128-n8:16:32:64-S128"
target triple = "x86_64-pc-linux-gnu"

@num_procs_ = dso_local local_unnamed_addr global i32 0, align 4
@recvCount = dso_local local_unnamed_addr global i32* null, align 8
@sendCount = dso_local local_unnamed_addr global i32* null, align 8

; Function Attrs: mustprogress nofree norecurse nosync nounwind uwtable
define dso_local void @_Z6kernelPi(i32* nocapture noundef writeonly %0) local_unnamed_addr #0 !dbg !9 {
  %2 = load i32, i32* @num_procs_, align 4, !tbaa !13
  %3 = icmp sgt i32 %2, 0, !dbg !17
  br i1 %3, label %4, label %69, !dbg !18

4:                                                ; preds = %1
  %5 = load i32*, i32** @recvCount, align 8, !tbaa !19
  %6 = load i32*, i32** @sendCount, align 8, !tbaa !19
  %7 = zext i32 %2 to i64, !dbg !17
  %8 = icmp ult i32 %2, 32, !dbg !18
  br i1 %8, label %65, label %9, !dbg !18

9:                                                ; preds = %4
  %10 = and i64 %7, 4294967264, !dbg !18
  br label %11, !dbg !18

11:                                               ; preds = %11, %9
  %12 = phi i64 [ 0, %9 ], [ %53, %11 ], !dbg !21
  %13 = phi <8 x i32> [ zeroinitializer, %9 ], [ %49, %11 ]
  %14 = phi <8 x i32> [ zeroinitializer, %9 ], [ %50, %11 ]
  %15 = phi <8 x i32> [ zeroinitializer, %9 ], [ %51, %11 ]
  %16 = phi <8 x i32> [ zeroinitializer, %9 ], [ %52, %11 ]
  %17 = phi <8 x i32> [ zeroinitializer, %9 ], [ %33, %11 ]
  %18 = phi <8 x i32> [ zeroinitializer, %9 ], [ %34, %11 ]
  %19 = phi <8 x i32> [ zeroinitializer, %9 ], [ %35, %11 ]
  %20 = phi <8 x i32> [ zeroinitializer, %9 ], [ %36, %11 ]
  %21 = getelementptr inbounds i32, i32* %5, i64 %12, !dbg !21
  %22 = bitcast i32* %21 to <8 x i32>*, !dbg !22
  %23 = load <8 x i32>, <8 x i32>* %22, align 4, !dbg !22, !tbaa !13
  %24 = getelementptr inbounds i32, i32* %21, i64 8, !dbg !22
  %25 = bitcast i32* %24 to <8 x i32>*, !dbg !22
  %26 = load <8 x i32>, <8 x i32>* %25, align 4, !dbg !22, !tbaa !13
  %27 = getelementptr inbounds i32, i32* %21, i64 16, !dbg !22
  %28 = bitcast i32* %27 to <8 x i32>*, !dbg !22
  %29 = load <8 x i32>, <8 x i32>* %28, align 4, !dbg !22, !tbaa !13
  %30 = getelementptr inbounds i32, i32* %21, i64 24, !dbg !22
  %31 = bitcast i32* %30 to <8 x i32>*, !dbg !22
  %32 = load <8 x i32>, <8 x i32>* %31, align 4, !dbg !22, !tbaa !13
  %33 = add <8 x i32> %23, %17, !dbg !23
  %34 = add <8 x i32> %26, %18, !dbg !23
  %35 = add <8 x i32> %29, %19, !dbg !23
  %36 = add <8 x i32> %32, %20, !dbg !23
  %37 = getelementptr inbounds i32, i32* %6, i64 %12, !dbg !21
  %38 = bitcast i32* %37 to <8 x i32>*, !dbg !24
  %39 = load <8 x i32>, <8 x i32>* %38, align 4, !dbg !24, !tbaa !13
  %40 = getelementptr inbounds i32, i32* %37, i64 8, !dbg !24
  %41 = bitcast i32* %40 to <8 x i32>*, !dbg !24
  %42 = load <8 x i32>, <8 x i32>* %41, align 4, !dbg !24, !tbaa !13
  %43 = getelementptr inbounds i32, i32* %37, i64 16, !dbg !24
  %44 = bitcast i32* %43 to <8 x i32>*, !dbg !24
  %45 = load <8 x i32>, <8 x i32>* %44, align 4, !dbg !24, !tbaa !13
  %46 = getelementptr inbounds i32, i32* %37, i64 24, !dbg !24
  %47 = bitcast i32* %46 to <8 x i32>*, !dbg !24
  %48 = load <8 x i32>, <8 x i32>* %47, align 4, !dbg !24, !tbaa !13
  %49 = add <8 x i32> %39, %13, !dbg !25
  %50 = add <8 x i32> %42, %14, !dbg !25
  %51 = add <8 x i32> %45, %15, !dbg !25
  %52 = add <8 x i32> %48, %16, !dbg !25
  %53 = add nuw i64 %12, 32, !dbg !21
  %54 = icmp eq i64 %53, %10, !dbg !21
  br i1 %54, label %55, label %11, !dbg !21, !llvm.loop !26

55:                                               ; preds = %11
  %56 = add <8 x i32> %34, %33, !dbg !18
  %57 = add <8 x i32> %35, %56, !dbg !18
  %58 = add <8 x i32> %36, %57, !dbg !18
  %59 = call i32 @llvm.vector.reduce.add.v8i32(<8 x i32> %58), !dbg !18
  %60 = add <8 x i32> %50, %49, !dbg !18
  %61 = add <8 x i32> %51, %60, !dbg !18
  %62 = add <8 x i32> %52, %61, !dbg !18
  %63 = call i32 @llvm.vector.reduce.add.v8i32(<8 x i32> %62), !dbg !18
  %64 = icmp eq i64 %10, %7, !dbg !18
  br i1 %64, label %69, label %65, !dbg !18

65:                                               ; preds = %4, %55
  %66 = phi i64 [ 0, %4 ], [ %10, %55 ]
  %67 = phi i32 [ 0, %4 ], [ %63, %55 ]
  %68 = phi i32 [ 0, %4 ], [ %59, %55 ]
  br label %73, !dbg !18

69:                                               ; preds = %73, %55, %1
  %70 = phi i32 [ 0, %1 ], [ %59, %55 ], [ %79, %73 ], !dbg !30
  %71 = phi i32 [ 0, %1 ], [ %63, %55 ], [ %82, %73 ], !dbg !30
  store i32 %70, i32* %0, align 4, !dbg !31, !tbaa !13
  %72 = getelementptr inbounds i32, i32* %0, i64 1, !dbg !32
  store i32 %71, i32* %72, align 4, !dbg !33, !tbaa !13
  ret void, !dbg !34

73:                                               ; preds = %65, %73
  %74 = phi i64 [ %83, %73 ], [ %66, %65 ]
  %75 = phi i32 [ %82, %73 ], [ %67, %65 ]
  %76 = phi i32 [ %79, %73 ], [ %68, %65 ]
  %77 = getelementptr inbounds i32, i32* %5, i64 %74, !dbg !22
  %78 = load i32, i32* %77, align 4, !dbg !22, !tbaa !13
  %79 = add nsw i32 %78, %76, !dbg !23
  %80 = getelementptr inbounds i32, i32* %6, i64 %74, !dbg !24
  %81 = load i32, i32* %80, align 4, !dbg !24, !tbaa !13
  %82 = add nsw i32 %81, %75, !dbg !25
  %83 = add nuw nsw i64 %74, 1, !dbg !21
  %84 = icmp eq i64 %83, %7, !dbg !17
  br i1 %84, label %69, label %73, !dbg !18, !llvm.loop !35
}

; Function Attrs: nofree nosync nounwind readnone willreturn
declare i32 @llvm.vector.reduce.add.v8i32(<8 x i32>) #1

attributes #0 = { mustprogress nofree norecurse nosync nounwind uwtable "frame-pointer"="none" "min-legal-vector-width"="0" "no-trapping-math"="true" "stack-protector-buffer-size"="8" "target-cpu"="x86-64" "target-features"="+avx,+avx2,+crc32,+cx8,+fxsr,+mmx,+popcnt,+sse,+sse2,+sse3,+sse4.1,+sse4.2,+ssse3,+x87,+xsave" "tune-cpu"="generic" }
attributes #1 = { nofree nosync nounwind readnone willreturn }

!llvm.dbg.cu = !{!0}
!llvm.module.flags = !{!2, !3, !4, !5, !6, !7}
!llvm.ident = !{!8}

!0 = distinct !DICompileUnit(language: DW_LANG_C_plus_plus_14, file: !1, producer: "Debian clang version 14.0.6", isOptimized: true, runtimeVersion: 0, emissionKind: LineTablesOnly, splitDebugInlining: false, nameTableKind: None)
!1 = !DIFile(filename: "/workspace/eval/expression_study/results_integer_reduction_rev5/miniAero_setupCommunication_independent_integer_reductions/original/kernel.cpp", directory: "/workspace/eval/expression_study/results_integer_reduction_rev5/miniAero_setupCommunication_independent_integer_reductions/original", checksumkind: CSK_MD5, checksum: "9d2ae3aa24c5546b4c2a4074fe13a904")
!2 = !{i32 7, !"Dwarf Version", i32 5}
!3 = !{i32 2, !"Debug Info Version", i32 3}
!4 = !{i32 1, !"wchar_size", i32 4}
!5 = !{i32 7, !"PIC Level", i32 2}
!6 = !{i32 7, !"PIE Level", i32 2}
!7 = !{i32 7, !"uwtable", i32 1}
!8 = !{!"Debian clang version 14.0.6"}
!9 = distinct !DISubprogram(name: "kernel", scope: !10, file: !10, line: 4, type: !11, scopeLine: 4, flags: DIFlagPrototyped | DIFlagAllCallsDescribed, spFlags: DISPFlagDefinition | DISPFlagOptimized, unit: !0, retainedNodes: !12)
!10 = !DIFile(filename: "kernel.cpp", directory: "/workspace/eval/expression_study/results_integer_reduction_rev5/miniAero_setupCommunication_independent_integer_reductions/original", checksumkind: CSK_MD5, checksum: "9d2ae3aa24c5546b4c2a4074fe13a904")
!11 = !DISubroutineType(types: !12)
!12 = !{}
!13 = !{!14, !14, i64 0}
!14 = !{!"int", !15, i64 0}
!15 = !{!"omnipotent char", !16, i64 0}
!16 = !{!"Simple C++ TBAA"}
!17 = !DILocation(line: 7, column: 15, scope: !9)
!18 = !DILocation(line: 7, column: 1, scope: !9)
!19 = !{!20, !20, i64 0}
!20 = !{!"any pointer", !15, i64 0}
!21 = !DILocation(line: 7, column: 28, scope: !9)
!22 = !DILocation(line: 8, column: 24, scope: !9)
!23 = !DILocation(line: 8, column: 21, scope: !9)
!24 = !DILocation(line: 9, column: 24, scope: !9)
!25 = !DILocation(line: 9, column: 21, scope: !9)
!26 = distinct !{!26, !18, !27, !28, !29}
!27 = !DILocation(line: 10, column: 3, scope: !9)
!28 = !{!"llvm.loop.mustprogress"}
!29 = !{!"llvm.loop.isvectorized", i32 1}
!30 = !DILocation(line: 0, scope: !9)
!31 = !DILocation(line: 11, column: 15, scope: !9)
!32 = !DILocation(line: 12, column: 3, scope: !9)
!33 = !DILocation(line: 12, column: 15, scope: !9)
!34 = !DILocation(line: 13, column: 1, scope: !9)
!35 = distinct !{!35, !18, !27, !28, !36, !29}
!36 = !{!"llvm.loop.unroll.runtime.disable"}
