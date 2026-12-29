; ModuleID = '/workspace/eval/expression_study/results_rev5_transfer/study/BabelStream_SYCL2020_double_init_arrays_even_odd_fission/original/kernel.cpp'
source_filename = "/workspace/eval/expression_study/results_rev5_transfer/study/BabelStream_SYCL2020_double_init_arrays_even_odd_fission/original/kernel.cpp"
target datalayout = "e-m:e-p270:32:32-p271:32:32-p272:64:64-i64:64-f80:128-n8:16:32:64-S128"
target triple = "x86_64-pc-linux-gnu"

; Function Attrs: mustprogress nofree norecurse nosync nounwind uwtable writeonly
define dso_local void @_Z6kernelmPdS_S_ddd(i64 noundef %0, double* nocapture noundef writeonly %1, double* nocapture noundef writeonly %2, double* nocapture noundef writeonly %3, double noundef %4, double noundef %5, double noundef %6) local_unnamed_addr #0 !dbg !9 {
  %8 = icmp eq i64 %0, 0, !dbg !13
  br i1 %8, label %158, label %9, !dbg !14

9:                                                ; preds = %7
  %10 = icmp ult i64 %0, 16, !dbg !14
  br i1 %10, label %144, label %11, !dbg !14

11:                                               ; preds = %9
  %12 = getelementptr double, double* %1, i64 %0, !dbg !14
  %13 = getelementptr double, double* %2, i64 %0, !dbg !14
  %14 = getelementptr double, double* %3, i64 %0, !dbg !14
  %15 = icmp ugt double* %13, %1, !dbg !14
  %16 = icmp ugt double* %12, %2, !dbg !14
  %17 = and i1 %15, %16, !dbg !14
  %18 = icmp ugt double* %14, %1, !dbg !14
  %19 = icmp ugt double* %12, %3, !dbg !14
  %20 = and i1 %18, %19, !dbg !14
  %21 = or i1 %17, %20, !dbg !14
  %22 = icmp ugt double* %14, %2, !dbg !14
  %23 = icmp ugt double* %13, %3, !dbg !14
  %24 = and i1 %22, %23, !dbg !14
  %25 = or i1 %21, %24, !dbg !14
  br i1 %25, label %144, label %26, !dbg !14

26:                                               ; preds = %11
  %27 = and i64 %0, -16, !dbg !14
  %28 = insertelement <4 x double> poison, double %4, i64 0, !dbg !14
  %29 = shufflevector <4 x double> %28, <4 x double> poison, <4 x i32> zeroinitializer, !dbg !14
  %30 = insertelement <4 x double> poison, double %4, i64 0, !dbg !14
  %31 = shufflevector <4 x double> %30, <4 x double> poison, <4 x i32> zeroinitializer, !dbg !14
  %32 = insertelement <4 x double> poison, double %4, i64 0, !dbg !14
  %33 = shufflevector <4 x double> %32, <4 x double> poison, <4 x i32> zeroinitializer, !dbg !14
  %34 = insertelement <4 x double> poison, double %4, i64 0, !dbg !14
  %35 = shufflevector <4 x double> %34, <4 x double> poison, <4 x i32> zeroinitializer, !dbg !14
  %36 = insertelement <4 x double> poison, double %5, i64 0, !dbg !14
  %37 = shufflevector <4 x double> %36, <4 x double> poison, <4 x i32> zeroinitializer, !dbg !14
  %38 = insertelement <4 x double> poison, double %5, i64 0, !dbg !14
  %39 = shufflevector <4 x double> %38, <4 x double> poison, <4 x i32> zeroinitializer, !dbg !14
  %40 = insertelement <4 x double> poison, double %5, i64 0, !dbg !14
  %41 = shufflevector <4 x double> %40, <4 x double> poison, <4 x i32> zeroinitializer, !dbg !14
  %42 = insertelement <4 x double> poison, double %5, i64 0, !dbg !14
  %43 = shufflevector <4 x double> %42, <4 x double> poison, <4 x i32> zeroinitializer, !dbg !14
  %44 = insertelement <4 x double> poison, double %6, i64 0, !dbg !14
  %45 = shufflevector <4 x double> %44, <4 x double> poison, <4 x i32> zeroinitializer, !dbg !14
  %46 = insertelement <4 x double> poison, double %6, i64 0, !dbg !14
  %47 = shufflevector <4 x double> %46, <4 x double> poison, <4 x i32> zeroinitializer, !dbg !14
  %48 = insertelement <4 x double> poison, double %6, i64 0, !dbg !14
  %49 = shufflevector <4 x double> %48, <4 x double> poison, <4 x i32> zeroinitializer, !dbg !14
  %50 = insertelement <4 x double> poison, double %6, i64 0, !dbg !14
  %51 = shufflevector <4 x double> %50, <4 x double> poison, <4 x i32> zeroinitializer, !dbg !14
  %52 = add i64 %27, -16, !dbg !14
  %53 = lshr exact i64 %52, 4, !dbg !14
  %54 = add nuw nsw i64 %53, 1, !dbg !14
  %55 = and i64 %54, 1, !dbg !14
  %56 = icmp eq i64 %52, 0, !dbg !14
  br i1 %56, label %114, label %57, !dbg !14

57:                                               ; preds = %26
  %58 = and i64 %54, 2305843009213693950, !dbg !14
  br label %59, !dbg !14

59:                                               ; preds = %59, %57
  %60 = phi i64 [ 0, %57 ], [ %111, %59 ], !dbg !15
  %61 = phi i64 [ 0, %57 ], [ %112, %59 ]
  %62 = getelementptr inbounds double, double* %1, i64 %60, !dbg !15
  %63 = bitcast double* %62 to <4 x double>*, !dbg !16
  store <4 x double> %29, <4 x double>* %63, align 8, !dbg !16, !tbaa !17, !alias.scope !21, !noalias !24
  %64 = getelementptr inbounds double, double* %62, i64 4, !dbg !16
  %65 = bitcast double* %64 to <4 x double>*, !dbg !16
  store <4 x double> %31, <4 x double>* %65, align 8, !dbg !16, !tbaa !17, !alias.scope !21, !noalias !24
  %66 = getelementptr inbounds double, double* %62, i64 8, !dbg !16
  %67 = bitcast double* %66 to <4 x double>*, !dbg !16
  store <4 x double> %33, <4 x double>* %67, align 8, !dbg !16, !tbaa !17, !alias.scope !21, !noalias !24
  %68 = getelementptr inbounds double, double* %62, i64 12, !dbg !16
  %69 = bitcast double* %68 to <4 x double>*, !dbg !16
  store <4 x double> %35, <4 x double>* %69, align 8, !dbg !16, !tbaa !17, !alias.scope !21, !noalias !24
  %70 = getelementptr inbounds double, double* %2, i64 %60, !dbg !15
  %71 = bitcast double* %70 to <4 x double>*, !dbg !27
  store <4 x double> %37, <4 x double>* %71, align 8, !dbg !27, !tbaa !17, !alias.scope !28, !noalias !29
  %72 = getelementptr inbounds double, double* %70, i64 4, !dbg !27
  %73 = bitcast double* %72 to <4 x double>*, !dbg !27
  store <4 x double> %39, <4 x double>* %73, align 8, !dbg !27, !tbaa !17, !alias.scope !28, !noalias !29
  %74 = getelementptr inbounds double, double* %70, i64 8, !dbg !27
  %75 = bitcast double* %74 to <4 x double>*, !dbg !27
  store <4 x double> %41, <4 x double>* %75, align 8, !dbg !27, !tbaa !17, !alias.scope !28, !noalias !29
  %76 = getelementptr inbounds double, double* %70, i64 12, !dbg !27
  %77 = bitcast double* %76 to <4 x double>*, !dbg !27
  store <4 x double> %43, <4 x double>* %77, align 8, !dbg !27, !tbaa !17, !alias.scope !28, !noalias !29
  %78 = getelementptr inbounds double, double* %3, i64 %60, !dbg !15
  %79 = bitcast double* %78 to <4 x double>*, !dbg !30
  store <4 x double> %45, <4 x double>* %79, align 8, !dbg !30, !tbaa !17, !alias.scope !29
  %80 = getelementptr inbounds double, double* %78, i64 4, !dbg !30
  %81 = bitcast double* %80 to <4 x double>*, !dbg !30
  store <4 x double> %47, <4 x double>* %81, align 8, !dbg !30, !tbaa !17, !alias.scope !29
  %82 = getelementptr inbounds double, double* %78, i64 8, !dbg !30
  %83 = bitcast double* %82 to <4 x double>*, !dbg !30
  store <4 x double> %49, <4 x double>* %83, align 8, !dbg !30, !tbaa !17, !alias.scope !29
  %84 = getelementptr inbounds double, double* %78, i64 12, !dbg !30
  %85 = bitcast double* %84 to <4 x double>*, !dbg !30
  store <4 x double> %51, <4 x double>* %85, align 8, !dbg !30, !tbaa !17, !alias.scope !29
  %86 = or i64 %60, 16, !dbg !15
  %87 = getelementptr inbounds double, double* %1, i64 %86, !dbg !15
  %88 = bitcast double* %87 to <4 x double>*, !dbg !16
  store <4 x double> %29, <4 x double>* %88, align 8, !dbg !16, !tbaa !17, !alias.scope !21, !noalias !24
  %89 = getelementptr inbounds double, double* %87, i64 4, !dbg !16
  %90 = bitcast double* %89 to <4 x double>*, !dbg !16
  store <4 x double> %31, <4 x double>* %90, align 8, !dbg !16, !tbaa !17, !alias.scope !21, !noalias !24
  %91 = getelementptr inbounds double, double* %87, i64 8, !dbg !16
  %92 = bitcast double* %91 to <4 x double>*, !dbg !16
  store <4 x double> %33, <4 x double>* %92, align 8, !dbg !16, !tbaa !17, !alias.scope !21, !noalias !24
  %93 = getelementptr inbounds double, double* %87, i64 12, !dbg !16
  %94 = bitcast double* %93 to <4 x double>*, !dbg !16
  store <4 x double> %35, <4 x double>* %94, align 8, !dbg !16, !tbaa !17, !alias.scope !21, !noalias !24
  %95 = getelementptr inbounds double, double* %2, i64 %86, !dbg !15
  %96 = bitcast double* %95 to <4 x double>*, !dbg !27
  store <4 x double> %37, <4 x double>* %96, align 8, !dbg !27, !tbaa !17, !alias.scope !28, !noalias !29
  %97 = getelementptr inbounds double, double* %95, i64 4, !dbg !27
  %98 = bitcast double* %97 to <4 x double>*, !dbg !27
  store <4 x double> %39, <4 x double>* %98, align 8, !dbg !27, !tbaa !17, !alias.scope !28, !noalias !29
  %99 = getelementptr inbounds double, double* %95, i64 8, !dbg !27
  %100 = bitcast double* %99 to <4 x double>*, !dbg !27
  store <4 x double> %41, <4 x double>* %100, align 8, !dbg !27, !tbaa !17, !alias.scope !28, !noalias !29
  %101 = getelementptr inbounds double, double* %95, i64 12, !dbg !27
  %102 = bitcast double* %101 to <4 x double>*, !dbg !27
  store <4 x double> %43, <4 x double>* %102, align 8, !dbg !27, !tbaa !17, !alias.scope !28, !noalias !29
  %103 = getelementptr inbounds double, double* %3, i64 %86, !dbg !15
  %104 = bitcast double* %103 to <4 x double>*, !dbg !30
  store <4 x double> %45, <4 x double>* %104, align 8, !dbg !30, !tbaa !17, !alias.scope !29
  %105 = getelementptr inbounds double, double* %103, i64 4, !dbg !30
  %106 = bitcast double* %105 to <4 x double>*, !dbg !30
  store <4 x double> %47, <4 x double>* %106, align 8, !dbg !30, !tbaa !17, !alias.scope !29
  %107 = getelementptr inbounds double, double* %103, i64 8, !dbg !30
  %108 = bitcast double* %107 to <4 x double>*, !dbg !30
  store <4 x double> %49, <4 x double>* %108, align 8, !dbg !30, !tbaa !17, !alias.scope !29
  %109 = getelementptr inbounds double, double* %103, i64 12, !dbg !30
  %110 = bitcast double* %109 to <4 x double>*, !dbg !30
  store <4 x double> %51, <4 x double>* %110, align 8, !dbg !30, !tbaa !17, !alias.scope !29
  %111 = add nuw i64 %60, 32, !dbg !15
  %112 = add i64 %61, 2, !dbg !15
  %113 = icmp eq i64 %112, %58, !dbg !15
  br i1 %113, label %114, label %59, !dbg !15, !llvm.loop !31

114:                                              ; preds = %59, %26
  %115 = phi i64 [ 0, %26 ], [ %111, %59 ]
  %116 = icmp eq i64 %55, 0, !dbg !15
  br i1 %116, label %142, label %117, !dbg !15

117:                                              ; preds = %114
  %118 = getelementptr inbounds double, double* %1, i64 %115, !dbg !15
  %119 = bitcast double* %118 to <4 x double>*, !dbg !16
  store <4 x double> %29, <4 x double>* %119, align 8, !dbg !16, !tbaa !17, !alias.scope !21, !noalias !24
  %120 = getelementptr inbounds double, double* %118, i64 4, !dbg !16
  %121 = bitcast double* %120 to <4 x double>*, !dbg !16
  store <4 x double> %31, <4 x double>* %121, align 8, !dbg !16, !tbaa !17, !alias.scope !21, !noalias !24
  %122 = getelementptr inbounds double, double* %118, i64 8, !dbg !16
  %123 = bitcast double* %122 to <4 x double>*, !dbg !16
  store <4 x double> %33, <4 x double>* %123, align 8, !dbg !16, !tbaa !17, !alias.scope !21, !noalias !24
  %124 = getelementptr inbounds double, double* %118, i64 12, !dbg !16
  %125 = bitcast double* %124 to <4 x double>*, !dbg !16
  store <4 x double> %35, <4 x double>* %125, align 8, !dbg !16, !tbaa !17, !alias.scope !21, !noalias !24
  %126 = getelementptr inbounds double, double* %2, i64 %115, !dbg !15
  %127 = bitcast double* %126 to <4 x double>*, !dbg !27
  store <4 x double> %37, <4 x double>* %127, align 8, !dbg !27, !tbaa !17, !alias.scope !28, !noalias !29
  %128 = getelementptr inbounds double, double* %126, i64 4, !dbg !27
  %129 = bitcast double* %128 to <4 x double>*, !dbg !27
  store <4 x double> %39, <4 x double>* %129, align 8, !dbg !27, !tbaa !17, !alias.scope !28, !noalias !29
  %130 = getelementptr inbounds double, double* %126, i64 8, !dbg !27
  %131 = bitcast double* %130 to <4 x double>*, !dbg !27
  store <4 x double> %41, <4 x double>* %131, align 8, !dbg !27, !tbaa !17, !alias.scope !28, !noalias !29
  %132 = getelementptr inbounds double, double* %126, i64 12, !dbg !27
  %133 = bitcast double* %132 to <4 x double>*, !dbg !27
  store <4 x double> %43, <4 x double>* %133, align 8, !dbg !27, !tbaa !17, !alias.scope !28, !noalias !29
  %134 = getelementptr inbounds double, double* %3, i64 %115, !dbg !15
  %135 = bitcast double* %134 to <4 x double>*, !dbg !30
  store <4 x double> %45, <4 x double>* %135, align 8, !dbg !30, !tbaa !17, !alias.scope !29
  %136 = getelementptr inbounds double, double* %134, i64 4, !dbg !30
  %137 = bitcast double* %136 to <4 x double>*, !dbg !30
  store <4 x double> %47, <4 x double>* %137, align 8, !dbg !30, !tbaa !17, !alias.scope !29
  %138 = getelementptr inbounds double, double* %134, i64 8, !dbg !30
  %139 = bitcast double* %138 to <4 x double>*, !dbg !30
  store <4 x double> %49, <4 x double>* %139, align 8, !dbg !30, !tbaa !17, !alias.scope !29
  %140 = getelementptr inbounds double, double* %134, i64 12, !dbg !30
  %141 = bitcast double* %140 to <4 x double>*, !dbg !30
  store <4 x double> %51, <4 x double>* %141, align 8, !dbg !30, !tbaa !17, !alias.scope !29
  br label %142, !dbg !14

142:                                              ; preds = %114, %117
  %143 = icmp eq i64 %27, %0, !dbg !14
  br i1 %143, label %158, label %144, !dbg !14

144:                                              ; preds = %11, %9, %142
  %145 = phi i64 [ 0, %11 ], [ 0, %9 ], [ %27, %142 ]
  %146 = xor i64 %145, -1, !dbg !14
  %147 = and i64 %0, 1, !dbg !14
  %148 = icmp eq i64 %147, 0, !dbg !14
  br i1 %148, label %154, label %149, !dbg !14

149:                                              ; preds = %144
  %150 = getelementptr inbounds double, double* %1, i64 %145, !dbg !35
  store double %4, double* %150, align 8, !dbg !16, !tbaa !17
  %151 = getelementptr inbounds double, double* %2, i64 %145, !dbg !36
  store double %5, double* %151, align 8, !dbg !27, !tbaa !17
  %152 = getelementptr inbounds double, double* %3, i64 %145, !dbg !37
  store double %6, double* %152, align 8, !dbg !30, !tbaa !17
  %153 = or i64 %145, 1, !dbg !15
  br label %154, !dbg !14

154:                                              ; preds = %149, %144
  %155 = phi i64 [ %145, %144 ], [ %153, %149 ]
  %156 = sub i64 0, %0, !dbg !14
  %157 = icmp eq i64 %146, %156, !dbg !14
  br i1 %157, label %158, label %159, !dbg !14

158:                                              ; preds = %154, %159, %142, %7
  ret void, !dbg !38

159:                                              ; preds = %154, %159
  %160 = phi i64 [ %168, %159 ], [ %155, %154 ]
  %161 = getelementptr inbounds double, double* %1, i64 %160, !dbg !35
  store double %4, double* %161, align 8, !dbg !16, !tbaa !17
  %162 = getelementptr inbounds double, double* %2, i64 %160, !dbg !36
  store double %5, double* %162, align 8, !dbg !27, !tbaa !17
  %163 = getelementptr inbounds double, double* %3, i64 %160, !dbg !37
  store double %6, double* %163, align 8, !dbg !30, !tbaa !17
  %164 = add nuw i64 %160, 1, !dbg !15
  %165 = getelementptr inbounds double, double* %1, i64 %164, !dbg !35
  store double %4, double* %165, align 8, !dbg !16, !tbaa !17
  %166 = getelementptr inbounds double, double* %2, i64 %164, !dbg !36
  store double %5, double* %166, align 8, !dbg !27, !tbaa !17
  %167 = getelementptr inbounds double, double* %3, i64 %164, !dbg !37
  store double %6, double* %167, align 8, !dbg !30, !tbaa !17
  %168 = add nuw i64 %160, 2, !dbg !15
  %169 = icmp eq i64 %168, %0, !dbg !13
  br i1 %169, label %158, label %159, !dbg !14, !llvm.loop !39
}

attributes #0 = { mustprogress nofree norecurse nosync nounwind uwtable writeonly "frame-pointer"="none" "min-legal-vector-width"="0" "no-trapping-math"="true" "stack-protector-buffer-size"="8" "target-cpu"="x86-64" "target-features"="+avx,+avx2,+crc32,+cx8,+fxsr,+mmx,+popcnt,+sse,+sse2,+sse3,+sse4.1,+sse4.2,+ssse3,+x87,+xsave" "tune-cpu"="generic" }

!llvm.dbg.cu = !{!0}
!llvm.module.flags = !{!2, !3, !4, !5, !6, !7}
!llvm.ident = !{!8}

!0 = distinct !DICompileUnit(language: DW_LANG_C_plus_plus_14, file: !1, producer: "Debian clang version 14.0.6", isOptimized: true, runtimeVersion: 0, emissionKind: LineTablesOnly, splitDebugInlining: false, nameTableKind: None)
!1 = !DIFile(filename: "/workspace/eval/expression_study/results_rev5_transfer/study/BabelStream_SYCL2020_double_init_arrays_even_odd_fission/original/kernel.cpp", directory: "/workspace/eval/expression_study/results_rev5_transfer/study/BabelStream_SYCL2020_double_init_arrays_even_odd_fission/original", checksumkind: CSK_MD5, checksum: "23d5b8d3733fa6e7d7fd059b385d1fea")
!2 = !{i32 7, !"Dwarf Version", i32 5}
!3 = !{i32 2, !"Debug Info Version", i32 3}
!4 = !{i32 1, !"wchar_size", i32 4}
!5 = !{i32 7, !"PIC Level", i32 2}
!6 = !{i32 7, !"PIE Level", i32 2}
!7 = !{i32 7, !"uwtable", i32 1}
!8 = !{!"Debian clang version 14.0.6"}
!9 = distinct !DISubprogram(name: "kernel", scope: !10, file: !10, line: 3, type: !11, scopeLine: 3, flags: DIFlagPrototyped | DIFlagAllCallsDescribed, spFlags: DISPFlagDefinition | DISPFlagOptimized, unit: !0, retainedNodes: !12)
!10 = !DIFile(filename: "kernel.cpp", directory: "/workspace/eval/expression_study/results_rev5_transfer/study/BabelStream_SYCL2020_double_init_arrays_even_odd_fission/original", checksumkind: CSK_MD5, checksum: "23d5b8d3733fa6e7d7fd059b385d1fea")
!11 = !DISubroutineType(types: !12)
!12 = !{}
!13 = !DILocation(line: 4, column: 22, scope: !9)
!14 = !DILocation(line: 4, column: 1, scope: !9)
!15 = !DILocation(line: 4, column: 37, scope: !9)
!16 = !DILocation(line: 5, column: 10, scope: !9)
!17 = !{!18, !18, i64 0}
!18 = !{!"double", !19, i64 0}
!19 = !{!"omnipotent char", !20, i64 0}
!20 = !{!"Simple C++ TBAA"}
!21 = !{!22}
!22 = distinct !{!22, !23}
!23 = distinct !{!23, !"LVerDomain"}
!24 = !{!25, !26}
!25 = distinct !{!25, !23}
!26 = distinct !{!26, !23}
!27 = !DILocation(line: 6, column: 10, scope: !9)
!28 = !{!25}
!29 = !{!26}
!30 = !DILocation(line: 7, column: 10, scope: !9)
!31 = distinct !{!31, !14, !32, !33, !34}
!32 = !DILocation(line: 8, column: 3, scope: !9)
!33 = !{!"llvm.loop.mustprogress"}
!34 = !{!"llvm.loop.isvectorized", i32 1}
!35 = !DILocation(line: 5, column: 5, scope: !9)
!36 = !DILocation(line: 6, column: 5, scope: !9)
!37 = !DILocation(line: 7, column: 5, scope: !9)
!38 = !DILocation(line: 9, column: 1, scope: !9)
!39 = distinct !{!39, !14, !32, !33, !34}
